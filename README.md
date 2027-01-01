# StratiGraph Server

**The s3Dgraphy access API, over HTTP.** A thin FastAPI wrapper around the same
operations EMStudio's local bridge already calls — so a browser client can point at
a service instead of a sidecar, with nothing else changed.

Part of the StratiGraph ecosystem (CNR ISPC, Horizon Europe GA 101232855) with
[s3Dgraphy](../s3Dgraphy) (the reference implementation), EMStudio, EM-blender-tools
and EMLab.

**Where this sits.** StratiGraph Server is **the ROOM**: the graph *being edited right
now*, the relay that carries operations between the people editing it, the assets
that graph points at, and the IIIF manifests for its images. Its sibling
[StratiGraph Catalog](../StratiGraph Catalog) is **the REGISTER**: the studies as *published*. Same
bucket, same realm, different question.

| you want to… | read |
|---|---|
| see how all the pieces stand together | [`docs/ARCHITECTURE-SYSTEM.md`](docs/ARCHITECTURE-SYSTEM.md) |
| run the whole thing on a laptop | [`dev-stack/README-DEV.md`](dev-stack/README-DEV.md) |
| the one-command cheat-sheet (+ connect EMtools to the object store) | [`dev-stack/CHEATSHEET.md`](dev-stack/CHEATSHEET.md) |
| deploy it on a real host | [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) |
| know which URL is internal and which public | [`docs/URL-TOPOLOGY.md`](docs/URL-TOPOLOGY.md) |
| know why the two Heriverse images are not publishable yet | [`docs/HERIVERSE-IMMAGINI.md`](docs/HERIVERSE-IMMAGINI.md) |

> **Status: P0–P4.5.** Read endpoints, Keycloak auth, the S3 asset store
> (RustFS), the IIIF image layer, the WIRE 2 envelope, the room relay and
> structural real-time are all in and measured. What is left is ops (an institutional host) and the
> halves declared in the reports under `.claude/wip/reports/`.

<!-- documentation-map:start -->
## Where the documentation lives

Every tool of the two families keeps its manual beside its code, and publishes it at one of the two addresses below. A manual is changed in the repository of its own tool, never here.

| Tool | Code | Manual | Published at |
| --- | --- | --- | --- |
| **Extended Matrix** | | | |
| Extended Matrix (the language) | [`zalmoxes-laran/ExtendedMatrix`](https://github.com/zalmoxes-laran/ExtendedMatrix) | [`zalmoxes-laran/ExtendedMatrix-doc`](https://github.com/zalmoxes-laran/ExtendedMatrix-doc) | <https://docs.extendedmatrix.org/en/1.5/> |
| EMStudio (editor) | [`ExtendedMatrix/EMStudio`](https://github.com/ExtendedMatrix/EMStudio) | [`ExtendedMatrix/EMStudio-doc`](https://github.com/ExtendedMatrix/EMStudio-doc) | <https://docs.extendedmatrix.org/projects/emstudio-doc/en/1.6/> |
| EM Tools (Blender add-on) | [`zalmoxes-laran/EM-blender-tools`](https://github.com/zalmoxes-laran/EM-blender-tools) | [`zalmoxes-laran/EM-blender-tools-doc`](https://github.com/zalmoxes-laran/EM-blender-tools-doc) | <https://docs.extendedmatrix.org/projects/EM-tools/en/1.5/> |
| s3Dgraphy (library) | [`ExtendedMatrix/s3Dgraphy`](https://github.com/ExtendedMatrix/s3Dgraphy) | same repository, `docs/` | <https://docs.extendedmatrix.org/projects/s3dgraphy/en/v1.5/> |
| 3D Survey Collection | [`zalmoxes-laran/3D-survey-collection`](https://github.com/zalmoxes-laran/3D-survey-collection) | [`zalmoxes-laran/3D-survey-collection-doc`](https://github.com/zalmoxes-laran/3D-survey-collection-doc) | <https://docs.extendedmatrix.org/projects/3DSC/en/1.7.0/> |
| Heriverse (web runtime) | [`StratiGraph-ECCCH/Heriverse`](https://github.com/StratiGraph-ECCCH/Heriverse) | [`StratiGraph-ECCCH/Heriverse-doc`](https://github.com/StratiGraph-ECCCH/Heriverse-doc) | <https://docs.extendedmatrix.org/projects/heriverse/en/1.5/> |
| **StratiGraph** | | | |
| The node, and its catalogue | [`StratiGraph-ECCCH/stratigraph-server`](https://github.com/StratiGraph-ECCCH/stratigraph-server) | same repository, `docs/` | <https://docs.stratigraph-eccch.eu/projects/node/en/latest/> |
| StratiField (field assistant) | [`StratiGraph-ECCCH/stratigraph-stratifield`](https://github.com/StratiGraph-ECCCH/stratigraph-stratifield) | same repository, `docs/` | <https://docs.stratigraph-eccch.eu/projects/field/en/latest/> |
| Recording templates | [`StratiGraph-ECCCH/stratigraph-templates`](https://github.com/StratiGraph-ECCCH/stratigraph-templates) | same repository, `docs/` | <https://docs.stratigraph-eccch.eu/projects/templates/en/v0.1.0/> |
| The welcome page of the manuals | — | [`StratiGraph-ECCCH/stratigraph-docs`](https://github.com/StratiGraph-ECCCH/stratigraph-docs) | <https://docs.stratigraph-eccch.eu> |
| The StratiGraph Academy | — | [`StratiGraph-ECCCH/stratigraph-academy`](https://github.com/StratiGraph-ECCCH/stratigraph-academy) | <https://academy.stratigraph-eccch.eu> |

<!-- documentation-map:end -->

## The two rules that shape this repo

**1. FastAPI lives only here.** s3Dgraphy stays a pure library — no web framework,
no transport, no server — and StratiGraph Server is the one place that knows about HTTP. The
corollary is the useful part: **StratiGraph Server adds no logic.** Every endpoint is a call
into `s3dgraphy.api`; if an operation needs to compute something, that something
belongs in the library, where it is testable without a server and reusable by
EMStudio, EMtools and EMLab. There is a test that reads `app/main.py` and fails if
it ever reaches past the `api` surface into s3Dgraphy's internals.

**2. Stateless (12-factor).** No session, no upload directory, no database: the
document arrives in the request and leaves in the response. That is what makes
replicas behind a load balancer safe, and it is a property to defend — the first
endpoint that keeps a file on disk breaks it. (`.gitignore` says the same thing:
if it ever needs an entry for uploads, fix the code, not the ignore list.)

### …and the exception, named (P4.2)

A **real-time relay holds connections**: it cannot be stateless, and pretending
otherwise would be worse than saying so. `/v1/rooms/{id}/ws` is where a new *kind*
of state enters this service, and it comes with three fences that keep rule 2
meaningful rather than abandoned:

* **The durable truth is outside the process.** A room's snapshot goes to an
  store (`app/store.py`; Postgres in the deployment). What lives in RAM is a
  *working copy*, rebuilt from the snapshot when a cold room is opened — the
  process may die, the study does not live inside it. `GET /health` reports
  `snapshot_store`, so "do my snapshots survive a restart?" is one unauthenticated
  GET away.
* **Convergence stays in the library.** The relay applies each operation through
  `s3dgraphy.api` and re-broadcasts it. It does not transform, order or reconcile:
  the CRDT converges whatever the order (P4.1), which is exactly why a *relay* is
  enough and an operational-transform server is not. There is a test that fails if
  `app/ws.py` or `app/rooms.py` ever reaches past `api` — the same guard rule 1
  already had, extended to the stateful part.
* **Presence is ephemeral.** Who is connected, and what they have selected, lives
  in RAM and is lost on restart. That is correct: presence is about *now*, and a
  test asserts that none of it reaches the store.

Rooms are **sticky**: one instance owns a room. Several replicas would need the
op-log outside the process (a Redis stream, or the store) — the seam is written
down in `app/rooms.py` and deliberately not implemented.

## Endpoints

Every HTTP operation this build serves, grouped as `/docs` groups them, with the
one-line summary each route carries in OpenAPI. `token` says whether the route
needs a bearer token. The live, clickable list is `GET /docs` (at
`https://em.localhost:8443/em/docs` on the dev stack); a prose walk-through of
the room's two doors — the socket and REST — is
[`docs/REST-API.md`](docs/REST-API.md). The WebSocket of a room,
`/v1/rooms/{room_id}/ws`, is not in the table because OpenAPI does not describe
sockets. A browser opens it with `?ticket=` from `POST /v1/rooms/{room_id}/ws-ticket`
(1 January 2027), so the token stays in a header; `?token=` still works for pages
that do not know tickets, and the node blanks `token=` and `ticket=` in its own log
lines. The whole round is in [`docs/REST-API.md`](docs/REST-API.md).

`tests/test_la_documentazione_dice_il_vero.py` fails if this table and OpenAPI
disagree, in either direction. (Until 17 October 2026 the table listed the P0
read subset — 8 operations of 77 — and the sentence under it said 49.)

The **vocabularies** are the node's copy of the machine-wide vocabulary folder
of s3Dgraphy (`s3dgraphy.authorities.packages.vocab_dir()`; on a node set
`EM_VOCABULARIES_DIR` to a persistent path). Their reads are public because a
tier A or B package is made to travel; **tier C** (a stub, a local copy) is
never listed, searched nor served — the package route answers 403. The
`/v1/vocab/*` routes mirror EMStudio's desktop bridge (`tools/em_vocab.py`),
so its page works on the node; the three writes need the operator capability,
as `/v1/admin/*`.

The **store** (*scorta*) is what the node keeps of StratiGraph's public
resources so that a page served by it works without a network: today the
training paths and the vocabularies of tiers A and B, the list of what enters
being EMStudio's `docs/scorta.json` (copied by `sync-scorta.sh`). A field or
institutional node fills it by itself, in the background; `GET /v1/scorta`
says what is there and what did not arrive, and why. `/v1/training/*` serves
the paths with EMStudio's own engine, and opens only the store's packages:
an address in a request is refused. See `docs/SCORTA.md`.

Two operations depend on optional libraries: `POST /v1/export-ttl` needs
`rdflib`, `POST /v1/reproject` needs `pyproj`. `GET /v1/health` says in
`capabilities` whether this build has them, so a client never has to discover a
501 by trying.

| endpoint | what it does | token |
|---|---|---|
| `GET /v1/auth-config` | How to sign in to this node: realm, client and endpoints *(meta)* | — |
| `GET /v1/node` | What this node offers: its services and where they live *(meta)* | — |
| `GET /v1/node/class` | Which class of machine this node runs on, and what to expect *(meta)* | — |
| `GET /v1/health` | Liveness, versions and what this node can do *(meta)* | — |
| `GET /v1/whoami` | Who this token says you are *(meta)* | yes |
| `GET /v1/me/profile` | Your account here: name, language, picture, and whether you may change your password *(meta)* | yes |
| `PATCH /v1/me/profile` | Change your language, or take your picture away *(meta)* | yes |
| `PUT /v1/me/picture` | Put your picture: PNG, JPEG or WebP, at most 1 MB; the node re-encodes it *(meta)* | yes |
| `DELETE /v1/me/picture` | Take your picture away *(meta)* | yes |
| `GET /v1/me/picture` | Your picture on this node (JPEG, 256 px) *(meta)* | yes |
| `GET /v1/people/{orcid}/picture` | A person's picture on this node (JPEG, 256 px), for whoever holds a token here *(meta)* | yes |
| `POST /v1/me/password` | Change your own password on this node (where the node gives passwords) *(meta)* | yes |
| `GET /v1/access-request` | Your request for access to this node, and whether you may make one *(meta)* | yes |
| `POST /v1/access-request` | Ask for access to this institutional node (after signing in with ORCID) *(meta)* | yes |
| `DELETE /v1/access-request` | Withdraw your request for access to this node *(meta)* | yes |
| `POST /v1/health/reach` | Knock now on every dependency, and refresh the health *(meta)* | yes |
| `GET /health` | Unversioned probe alias — same payload as /v1/health *(meta)* | — |
| `GET /open` | The web half of an «Open in…» link (an HTML page) *(rooms)* | — |
| `POST /v1/handoff/parse` | Read an «Open in…» link: which server, which room *(rooms)* | — |
| `GET /v1/rooms` | The rooms you have a role in *(rooms)* | yes |
| `POST /v1/rooms` | Create a room *(rooms)* | yes |
| `GET /v1/rooms/{room_id}` | One room: its title, its containers, its state *(rooms)* | yes |
| `DELETE /v1/rooms/{room_id}` | Put a room in the trash — or, from the trash, delete it (its assets stay, as orphans) *(rooms)* | yes |
| `POST /v1/rooms/{room_id}/restore` | Take a room back from the trash *(rooms)* | yes |
| `GET /v1/rooms/{room_id}/who` | Who is in the room now, and who wrote recently *(rooms)* | yes |
| `GET /v1/rooms/{room_id}/waiting` | What waits for a signature: fields a model composed, not yet validated *(rooms)* | yes |
| `GET /v1/rooms/{room_id}/statistics` | What the room holds: nodes, edges, epochs, gaps *(rooms)* | yes |
| `GET /v1/rooms/{room_id}/operators` | Who has written in this room *(rooms)* | yes |
| `GET /v1/rooms/{room_id}/changes` | What changed since an instant — counted, not replayed *(rooms)* | yes |
| `GET /v1/rooms/{room_id}/document` | The room's document now, with the cursor to resume from *(rooms)* | yes |
| `GET /v1/rooms/{room_id}/ops` | The operations that arrived after a cursor (the REST replay) *(rooms)* | yes |
| `POST /v1/rooms/{room_id}/ops` | Write graph operations into a room, over HTTP *(rooms)* | yes |
| `GET /v1/rooms/{room_id}/chat` | What was said in the room, in order *(rooms)* | yes |
| `POST /v1/rooms/{room_id}/archive` | Archive a room, or bring it back *(rooms)* | yes |
| `POST /v1/rooms/{room_id}/invites` | Create an invitation link to a room *(rooms)* | yes |
| `GET /v1/rooms/{room_id}/invites` | The invitation links of a room *(rooms)* | yes |
| `DELETE /v1/rooms/{room_id}/invites/{token_id}` | Revoke an invitation link *(rooms)* | yes |
| `POST /v1/join` | Accept an invitation link and enter the room *(rooms)* | yes |
| `GET /v1/rooms/{room_id}/open` | How to open this room in a tool, without typing anything *(rooms)* | yes |
| `GET /v1/rooms/{room_id}/todos` | The things to do that this room keeps *(rooms)* | yes |
| `GET /v1/rooms/{room_id}/recordings` | The recordings this room keeps, and what has been made of them *(rooms)* | yes |
| `POST /v1/rooms/{room_id}/recordings/{sha}/address` | An address for this recording that expires *(rooms)* | yes |
| `GET /v1/rooms/{room_id}/recordings/{sha}/bytes` | The bytes of a recording, for whoever holds an address that has not expired *(rooms)* | — |
| `POST /v1/rooms/{room_id}/proposals` | Confirm a selection of proposals, or throw the rest away *(rooms)* | yes |
| `POST /v1/phrasebook/feedback` | Say whether a phrase worked in the field *(rooms)* | yes |
| `GET /v1/phrasebook/feedback.csv` | The field's feedback on the phrasebook, as a CSV for the task force *(rooms)* | yes |
| `GET /v1/voice/disclaimer` | What the node says to whoever speaks: what is kept, how long, why — a DRAFT *(voice)* | — |
| `POST /v1/voice/archive` | Keep a voice recording for the quality of the voice tools, if the switches allow it *(voice)* | yes |
| `PATCH /v1/voice/archive/{entry_id}` | Complete a kept recording: its transcript, outcome, phrase *(voice)* | yes |
| `GET /v1/me/voice-consent` | Your consent to keep your voice recordings, and how many are kept *(voice)* | yes |
| `PUT /v1/me/voice-consent` | Give or withdraw your consent to keep your voice recordings *(voice)* | yes |
| `POST /v1/ai-feedback` | Say whether what an AI tool did was right: thumb up or down, a comment if you like *(voice)* | yes |
| `PATCH /v1/ai-feedback/{feedback_id}` | Change your feedback: the verdict, the comment *(voice)* | yes |
| `DELETE /v1/ai-feedback/{feedback_id}` | Take your feedback back *(voice)* | yes |
| `GET /v1/me/ai-feedback` | The feedback you gave on this node *(voice)* | yes |
| `DELETE /v1/me/ai-feedback` | Delete every feedback you gave on this node, now *(voice)* | yes |
| `POST /v1/rooms/{room_id}/handoff-ticket` | A one-minute ticket to open this room in a tool without signing in again *(rooms)* | yes |
| `POST /v1/handoff/redeem` | Spend an «Open in…» ticket: a token for that room *(rooms)* | — |
| `POST /v1/rooms/{room_id}/ws-ticket` | A one-use, thirty-second ticket to open this room's WebSocket without a token in the address *(rooms)* | yes |
| `POST /v1/rooms/{room_id}/objects` | Deposit an object and the record that says where it comes from *(assets)* | yes |
| `POST /v1/rooms/{room_id}/objects/{sha}/stamp` | Dissolve an already-emitted stamp into the node's index, byte for byte *(assets)* | yes |
| `GET /v1/rooms/{room_id}/objects/{sha}/stamp` | The stamp of a file, byte for byte (several: the list) *(assets)* | yes |
| `GET /v1/rooms/{room_id}/objects/{sha}/stamp/{stamp}` | One of the stamps of a file, by its own sha256 *(assets)* | yes |
| `GET /v1/rooms/{room_id}/objects/{sha}/hints` | The file's current words, as the hints beside it — only when they differ from the stamp's *(assets)* | yes |
| `POST /v1/rooms/{room_id}/objects/{sha}/hints` | A file's hints back to the node: newer words change its title and description *(assets)* | yes |
| `POST /v1/rooms/{room_id}/stamps` | The stamps of many files, in one zip, named as beside the file *(assets)* | yes |
| `GET /v1/rooms/{room_id}/objects/{sha}/dtc` | Everything this node can say about one object, in one read *(assets)* | yes |
| `GET /v1/dtc/profile/em-bucket-dtc/1` | The shape of a deposit's record, with its vocabulary inside *(assets)* | yes |
| `POST /v1/rooms/{room_id}/forget/{node_id}` | Forget what a removed node used to say (rewrites the room's journal) *(rooms)* | yes |
| `GET /v1/rooms/{room_id}/numbers` | The numbers kept aside in this room *(rooms)* | yes |
| `POST /v1/rooms/{room_id}/numbers` | Ask for the next free number, or keep one aside *(rooms)* | yes |
| `PUT /v1/rooms/{room_id}/asset` | Store a file in a room, addressed by its content *(assets)* | yes |
| `POST /v1/rooms/{room_id}/asset-reference` | On a personal node, put a project's file in the room by reference *(assets)* | yes |
| `GET /v1/rooms/{room_id}/inventory` | Every asset this room cites, and which ones this node holds *(assets)* | yes |
| `GET /v1/me/files` | Every file you may read on this node, searchable by its descriptors *(assets)* | yes |
| `GET /v1/rooms/{room_id}/files` | The files of a room you may read, searchable by their descriptors *(assets)* | yes |
| `GET /v1/rooms/{room_id}/files/{sha}/readers` | How many participants of this room could not read a file from here *(assets)* | yes |
| `POST /v1/rooms/{room_id}/objects/{sha}/address` | An address for a big open file that expires in minutes *(assets)* | yes |
| `GET /v1/rooms/{room_id}/sync-plan` | What this room would send to a peer, and what it would ask for *(assets)* | yes |
| `GET /v1/rooms/{room_id}/asset-home/{ref}` | Where a file lives, which rooms cite it, and what you may do *(assets)* | yes |
| `POST /v1/rooms/{room_id}/asset-home/{ref}` | Make this room the file's only home (no bytes travel) *(assets)* | yes |
| `POST /v1/rooms/{room_id}/uploads` | Start a resumable upload of a large file *(assets)* | yes |
| `GET, HEAD /v1/rooms/{room_id}/uploads/{upload_id}` | How far a resumable upload has got *(assets)* | yes |
| `PATCH /v1/rooms/{room_id}/uploads/{upload_id}` | Send the next piece of a resumable upload *(assets)* | yes |
| `DELETE /v1/rooms/{room_id}/uploads/{upload_id}` | Abandon a resumable upload *(assets)* | yes |
| `GET, HEAD /v1/rooms/{room_id}/asset/{ref}` | Download an asset of a room (Range requests welcome) *(assets)* | yes |
| `GET, HEAD /v1/assets/{ref}` | Download an asset by its digest, through no room (Range requests welcome) *(assets)* | yes |
| `DELETE /v1/rooms/{room_id}/asset/{ref}` | Withdraw a photograph's bytes from this room (into the trash) *(assets)* | yes |
| `PUT /v1/rooms/{room_id}/blend-backup` | Keep a snapshot of a working Blender file *(assets)* | yes |
| `GET /v1/rooms/{room_id}/blend-backups` | Your Blender snapshots in this room, newest first *(assets)* | yes |
| `GET /v1/rooms/{room_id}/blend-backup/{sha256}` | One Blender snapshot back, byte for byte *(assets)* | yes |
| `GET /v1/rooms/{room_id}/blend-packages` | The Blender scene packages of a room, newest first *(assets)* | yes |
| `GET /v1/rooms/{room_id}/blend-package/{sha256}` | One Blender scene package, byte for byte *(assets)* | yes |
| `GET /v1/rooms/{room_id}/members` | Who is in a room, and with which role *(access)* | yes |
| `GET /v1/rooms/{room_id}/people` | The names of the people of a room (members only) *(access)* | yes |
| `PUT /v1/rooms/{room_id}/members/{orcid}` | Give someone a role in a room, or hand the room to a new owner *(access)* | yes |
| `DELETE /v1/rooms/{room_id}/members/{orcid}` | Take a person out of a room *(access)* | yes |
| `PUT /v1/rooms/{room_id}/groups/{group_id}` | Give a team a role in a room *(access)* | yes |
| `DELETE /v1/rooms/{room_id}/groups/{group_id}` | Take a team's role in a room away *(access)* | yes |
| `GET /v1/rooms/{room_id}/study-access` | Who may see the study: visibility and embargo *(access)* | yes |
| `PUT /v1/rooms/{room_id}/study-access` | Change who may see the study *(access)* | yes |
| `GET /v1/groups` | Every group this node knows *(access)* | yes |
| `PUT /v1/groups/{group_id}` | Create a group, or replace one you own *(access)* | yes |
| `DELETE /v1/groups/{group_id}` | Delete a group *(access)* | yes |
| `PUT /v1/groups/{group_id}/members/{orcid}` | Add a person to a group *(access)* | yes |
| `DELETE /v1/groups/{group_id}/members/{orcid}` | Take a person out of a group *(access)* | yes |
| `GET /v1/corpus` | The node's documentation corpus: the slice a study needs *(corpus)* | yes |
| `GET /v1/corpus/neighbourhood` | What made a file, and what it went on to make *(corpus)* | yes |
| `POST /v1/corpus/append` | One documentation act on the node's corpus *(corpus)* | yes |
| `POST /v1/corpus/merge` | Fold a project's file corpus into the node's corpus *(corpus)* | yes |
| `POST /v1/validate` | Check a document's format, and count what it holds *(graph)* | yes |
| `POST /v1/export-ttl` | Export a graph as Linked Data (Turtle) *(graph)* | yes |
| `POST /v1/reproject` | Move coordinates from one reference system to another *(geo)* | yes |
| `GET /v1/resolve-authority` | Look a term up in an authority (a thesaurus, a gazetteer) *(authority)* | yes |
| `POST /v1/resolve-authority` | Look several terms up in an authority at once *(authority)* | yes |
| `GET /v1/vocabularies/catalog.json` | The vocabulary packages this node serves (tiers A and B) *(vocabularies)* | — |
| `GET /v1/vocabularies/{vocab_id}.emvocab.zip` | One vocabulary package, rebuilt from the node's folder *(vocabularies)* | — |
| `GET /v1/vocab/installed` | The vocabularies installed on this node (tiers A and B) *(vocabularies)* | — |
| `GET /v1/vocab/search` | Candidates for a word in this node's vocabularies *(vocabularies)* | — |
| `GET /v1/vocab/concepts` | The concepts of some URIs, from this node's vocabularies *(vocabularies)* | — |
| `GET /v1/vocab/catalog` | The packages the central vocabulary repository offers *(vocabularies)* | — |
| `GET /v1/vocab/updates` | What the central repository has newer than this node *(vocabularies)* | — |
| `POST /v1/vocab/install` | Install a vocabulary package on this node (operators) *(vocabularies)* | yes |
| `POST /v1/vocab/remove` | Remove a vocabulary from this node (operators) *(vocabularies)* | yes |
| `POST /v1/vocab/fetch-local` | Download a tier C source onto this node only (operators) *(vocabularies)* | yes |
| `GET /v1/training/catalog` | The training paths this node keeps (em-training's catalogue, served by the node) *(training)* | — |
| `GET /v1/training/{pid}.emtraining` | One training package, byte for byte as it was published *(training)* | — |
| `POST /v1/training/open` | Read a training package: one of this node's paths ({id}) or one's own (the zip's bytes) *(training)* | — |
| `POST /v1/training/check` | Check a step of a lesson on the graph being drawn *(training)* | — |
| `GET /v1/scorta` | The node's store: what there is, of when, how heavy, what is newer, what did not arrive and why *(meta)* | — |
| `POST /v1/admin/scorta/update` | Update the node's store now, all of it or one item (operators) *(node)* | yes |
| `GET /v1/iiif-authz` | May the caller of this image request have it? (asked by the image proxy) *(iiif)* | — |
| `GET /v1/rooms/{room_id}/iiif/{target_id}/manifest` | The IIIF manifest of one item of a room *(iiif)* | — |
| `POST /v1/photogrammetry` | Reconstruct a set of photographs into a placed 3D model *(photogrammetry)* | yes |
| `GET /v1/photogrammetry/{job_id}` | How a photogrammetry job is going *(photogrammetry)* | yes |
| `POST /v1/rooms/{room_id}/documents/{document_id}/placement` | Place a document's 3D model: the judge decides whether it becomes a representation model *(photogrammetry)* | yes |
| `POST /v1/projections` | Project traces drawn on photographs onto the model *(photogrammetry)* | yes |
| `GET /v1/projections/{job_id}` | How a projection is going *(photogrammetry)* | yes |
| `GET /v1/rooms/{room_id}/projections` | The proposals made for this room's units *(photogrammetry)* | yes |
| `GET /v1/admin/whoami` | Am I an operator of this node? *(node)* | yes |
| `GET /v1/admin/rooms` | Every room on this node (operators) *(node)* | yes |
| `GET /v1/admin/storage` | What the node holds, and what does not line up (operators) *(node)* | yes |
| `DELETE /v1/admin/assets/{ref}` | Put an asset in the trash — or, from the trash, remove it from the node (operators) *(node)* | yes |
| `POST /v1/admin/assets/{ref}/restore` | Take an asset back from the trash (operators) *(node)* | yes |
| `GET /v1/admin/trash` | What is in the trash, and until when (operators) *(node)* | yes |
| `GET, HEAD /v1/admin/assets/{ref}` | Download any asset, through no room (operators) *(node)* | yes |
| `GET /v1/admin/assets/orphans` | Assets a room's deletion left with no room (operators) *(node)* | yes |
| `GET /v1/admin/assets` | The files the node holds, one by one (operators) *(node)* | yes |
| `GET /v1/admin/log` | What the console did, and who did it (operators) *(node)* | yes |
| `GET /v1/admin/node-key` | This node's public key, for another node's trust list (operators) *(node)* | yes |
| `GET /v1/models` | Which models this node offers, and which of them are sovereign *(node)* | yes |
| `POST /v1/ask` | Ask the model that covers a role, and count the call *(node)* | yes |
| `GET /v1/ask/usage` | How much was asked of the models, and of which ones *(node)* | yes |
| `POST /v1/ask/usage` | Count a use of a model made directly, not through the node *(node)* | yes |
| `POST /v1/ask/jobs` | Declare a round of work, with the ceiling it cannot pass *(node)* | yes |
| `GET /v1/ask/jobs` | The rounds of work you have open *(node)* | yes |
| `GET /v1/ask/jobs/{job_id}` | One round of work: what it has spent and what is left *(node)* | yes |
| `DELETE /v1/ask/jobs/{job_id}` | Close a round of work *(node)* | yes |
| `POST /v1/mcp` | The node's MCP surface: the rooms you work in, for an assistant *(node)* | yes |
| `GET /v1/rooms/{room_id}/proposals` | What an assistant would write in this room, waiting for a person *(rooms)* | yes |
| `POST /v1/rooms/{room_id}/proposals/{proposal_id}` | Confirm a proposal, or throw it away *(rooms)* | yes |
| `PUT /v1/rooms/{room_id}/mcp` | Let an assistant write in this room without a confirmation *(rooms)* | yes |
| `GET /v1/admin/node-class` | This machine, its class, and the voice test (operators) *(node)* | yes |
| `POST /v1/admin/node-class/probe` | Run the voice test of this machine again (operators) *(node)* | yes |
| `GET /v1/admin/voice-archive` | The voice archive: the switch, the period, what it holds (operators) *(node)* | yes |
| `PUT /v1/admin/voice-archive` | Switch the voice archive on or off for everybody, set its period (operators) *(node)* | yes |
| `PUT /v1/admin/voice-archive/consents/{orcid}` | Give or withdraw a person's consent on their behalf (operators) *(node)* | yes |
| `GET /v1/admin/voice-archive/entries` | The kept recordings, newest first (operators) *(node)* | yes |
| `GET /v1/admin/voice-archive/phrases` | Per phrase: the kept recordings, their outcomes, the field's feedback (operators) *(node)* | yes |
| `GET /v1/admin/voice-archive/entries/{entry_id}/audio` | Listen to a kept recording (operators) *(node)* | yes |
| `DELETE /v1/admin/voice-archive/entries/{entry_id}` | Delete a kept recording now (operators) *(node)* | yes |
| `POST /v1/admin/voice-archive/purge` | Delete now what has expired, reading the date on each object (operators) *(node)* | yes |
| `POST /v1/admin/voice-archive/export` | A test set for the phrasebook task force or ARC, from consented recordings only (operators) *(node)* | yes |
| `GET /v1/admin/voice-archive/exports` | Who exported the voice archive, when, for what (operators) *(node)* | yes |
| `GET /v1/admin/ai-feedback` | The feedback on the AI tools: the switch, the mechanisms, the picture (operators) *(node)* | yes |
| `GET /v1/admin/ai-feedback/summary` | The feedback, counted per mechanism and per version (operators) *(node)* | yes |
| `PUT /v1/admin/ai-feedback` | Switch the feedback on or off, and for which mechanisms (operators) *(node)* | yes |
| `GET /v1/admin/ai-feedback/entries` | The feedback, newest first (operators) *(node)* | yes |
| `DELETE /v1/admin/ai-feedback/people/{orcid}` | Delete every feedback of a person, on their request (operators) *(node)* | yes |
| `POST /v1/admin/ai-feedback/export` | The feedback and the consented recordings it is about, for the phrasebook task force or ARC (operators) *(node)* | yes |
| `GET /v1/admin/node-kind` | What kind of node this is, and what it lacks for that kind (operators) *(node)* | yes |
| `GET /v1/admin/node-card` | Who manages this node and whose child it is, as the public card says it (operators) *(node)* | yes |
| `PUT /v1/admin/node-card` | Write who manages this node, on the public card (operators) *(node)* | yes |
| `DELETE /v1/admin/people/{orcid}/picture` | Take a person's picture away (operators) *(node)* | yes |
| `GET /v1/admin/access-requests` | The requests for access to this node (operators) *(node)* | yes |
| `PUT /v1/admin/access-requests` | Receive access requests, or stop (operators) *(node)* | yes |
| `POST /v1/admin/access-requests/{orcid}/accept` | Accept a request: the person joins the register with the profile chosen (operators) *(node)* | yes |
| `POST /v1/admin/access-requests/{orcid}/close` | Close a request, with an optional line the person reads (operators) *(node)* | yes |
| `GET /v1/admin/trusted-nodes` | The nodes whose people packages this node accepts (operators) *(node)* | yes |
| `PUT /v1/admin/trusted-nodes/{name}` | Trust another node's packages (operators) *(node)* | yes |
| `DELETE /v1/admin/trusted-nodes/{name}` | Stop trusting another node (operators) *(node)* | yes |
| `POST /v1/admin/people-transfer/export` | A signed package of people for another node (operators) *(node)* | yes |
| `POST /v1/admin/people-transfer/preview` | What a people package would do here — nothing changes (operators) *(node)* | yes |
| `POST /v1/admin/people-transfer/import` | Bring a signed package of people in (operators) *(node)* | yes |
| `POST /v1/admin/people/{orcid}/correct` | Correct a wrong iD: access moves, signatures stay (operators) *(node)* | yes |
| `POST /v1/admin/people/reconcile` | Present the people not verified here to a trusted institutional node (operators) *(node)* | yes |
| `POST /v1/sync/people` | A trusted field node presents the people it could not verify *(node)* | — (a signed envelope) |
| `POST /v1/admin/people/travel` | Exchange the travelling people's languages and pictures with a trusted node now (operators) *(node)* | yes |
| `GET /v1/admin/people/travel` | The last exchange of the travelling people with each peer (operators) *(node)* | yes |
| `POST /v1/admin/people/{orcid}/name-proposal` | Accept or leave the name ORCID gives this person on another node (operators) *(node)* | yes |
| `POST /v1/sync/people/picture` | A trusted field node gives or takes the picture of a travelling person *(node)* | — (a signed envelope) |
| `POST /v1/admin/sync/held` | Of these digests, which ones this node holds (operators) *(node)* | yes |
| `GET /v1/admin/peers` | The nodes this one knows how to reach (operators) *(node)* | yes |
| `PUT /v1/admin/peers/{name}` | Where a trusted node lives (operators) *(node)* | yes |
| `DELETE /v1/admin/peers/{name}` | Forget where a node lives (operators) *(node)* | yes |
| `POST /v1/admin/peers/{name}/knock` | Knock at a peer: does its name resolve, does it answer (operators) *(node)* | yes |
| `POST /v1/sync/ask` | A trusted node asks which digests this one holds *(node)* | — (a signed envelope) |
| `POST /v1/sync/bytes` | A trusted node delivers the bytes of one asset *(node)* | — (a signed envelope) |
| `POST /v1/sync/bytes/offset` | How much of one asset a trusted node has already delivered *(node)* | — (a signed envelope) |
| `PATCH /v1/sync/bytes` | A trusted node delivers the next piece of one asset *(node)* | — (a signed envelope) |
| `POST /v1/sync/corpus` | A trusted node delivers the corpus section of its assets *(node)* | — (a signed envelope) |
| `POST /v1/sync/access` | A trusted node delivers the people of its rooms, first *(node)* | — (a signed envelope) |
| `POST /v1/sync/room` | A trusted node delivers a room's graph, after its bytes *(node)* | — (a signed envelope) |
| `POST /v1/sync/pull` | A twinned field node takes what this node keeps for it *(node)* | — (a signed envelope) |
| `POST /v1/admin/twinning/ticket` | Issue a twinning ticket for one field node (operators) *(node)* | yes |
| `POST /v1/admin/twinning/accept` | Accept a twinning ticket: trust, address, people, policies (operators) *(node)* | yes |
| `POST /v1/enrol` | Choose your password on a field node with your one-time enrolment code *(node)* | — |
| `GET /v1/me/enrolment-codes` | Your one-time enrolment codes for the field nodes this node twinned *(node)* | yes |
| `POST /v1/field-sign-in` | Sign in to a field node with your name (or iD) and password *(node)* | — |
| `POST /v1/field-sign-in/refresh` | Renew a session the node opened (sign-in by name, or a changed password) *(node)* | — |
| `POST /v1/admin/field/enrolment-code` | Issue a one-time enrolment code for one person, declaring their iD (field operators) *(node)* | yes |
| `GET /v1/admin/field/waits` | Who waits after five wrong passwords on this field node (operators) *(node)* | yes |
| `DELETE /v1/admin/field/waits/{orcid}` | Lift one person's wait on this field node (operators) *(node)* | yes |
| `GET /v1/admin/twinning/fields/{field}/cards` | The enrolment codes of a field's ticket, for printing the cards (operators) *(node)* | yes |
| `POST /v1/admin/twinning/receipt` | Take a field node's receipt: from expected to seen (operators) *(node)* | yes |
| `GET /v1/admin/twinning` | The field nodes this node twinned, and the nodes that twinned it (operators) *(node)* | yes |
| `GET /v1/admin/twinning/fields/{field}/waiting` | What this node keeps for a field node (operators) *(node)* | yes |
| `GET /v1/admin/twinning/peers/{peer}/waiting` | What the institutional node keeps for this node, asked now (operators) *(node)* | yes |
| `POST /v1/admin/twinning/peers/{peer}/round` | Push and take every room of the ticket now (operators) *(node)* | yes |
| `POST /v1/rooms/{room_id}/sync` | Deliver this room to a peer now: bytes, corpus, graph *(assets)* | yes |
| `GET /v1/admin/sync/auto` | The automatic delivery: on or off, to whom, which rooms (operators) *(node)* | yes |
| `PUT /v1/admin/sync/auto` | Switch the automatic delivery on or off (operators) *(node)* | yes |
| `GET /v1/admin/sync/last` | The last delivery that went through, and why the last one did not, per room (operators) *(node)* | yes |
| `GET /v1/people` | The names this node can put to an iD *(node)* | yes |
| `GET /v1/admin/people` | Everybody this node knows, with their profile (operators) *(node)* | yes |
| `PUT /v1/admin/people/{orcid}` | Add a person by ORCID, or change their name or profile (operators) *(node)* | yes |
| `DELETE /v1/admin/people/{orcid}` | Take a person off the node (operators) *(node)* | yes |
| `POST /v1/admin/people/{orcid}/password` | Set or reset a person's local password (operators) *(node)* | yes |
| `POST /v1/admin/people/{orcid}/trial` | Mark a person as a trial user (operators) *(node)* | yes |
| `DELETE /v1/admin/people/{orcid}/trial` | Remove the trial-user mark from a person (operators) *(node)* | yes |
| `PUT /v1/admin/rooms/{room_id}/owner` | Give a room nobody can manage a new owner (operators) *(node)* | yes |
| `GET /v1/admin/health` | The node's services, and how they are doing (operators) *(node)* | yes |
| `POST /v1/admin/rooms/{room_id}/archive` | Archive any room of the node (operators) *(node)* | yes |
| `POST /v1/admin/rooms/{room_id}/restore-revision` | Bring back an earlier revision of a room that does not read (operators) *(node)* | yes |
| `GET /v1/rooms/{room_id}/repair` | Diagnose a room: its faults, the revisions that read, what a repair would save and lose *(rooms)* | yes |
| `POST /v1/rooms/{room_id}/repair/preview` | Preview a repair of a room with a method and choices (writes nothing) *(rooms)* | yes |
| `POST /v1/rooms/{room_id}/repair/apply` | Apply a previewed repair: a new revision, confirmed by a person *(rooms)* | yes |
| `POST /v1/rooms/{room_id}/repair/release` | Open again files a repair kept closed (a person decides) *(rooms)* | yes |
| `POST /v1/rooms/{room_id}/versions` | Pin a version of the room: the state of now, with a name *(rooms)* | yes |
| `GET /v1/rooms/{room_id}/versions` | The pinned versions of a room *(rooms)* | yes |
| `GET /v1/rooms/{room_id}/versions/{pin_id}` | One pinned version, with the files it cites *(rooms)* | yes |
| `GET /v1/rooms/{room_id}/versions/{pin_id}/document` | A pinned version, opened read-only *(rooms)* | yes |
| `GET /v1/rooms/{room_id}/versions/{pin_id}/before-restore` | Before restoring: the files present, in the trash and missing *(rooms)* | yes |
| `POST /v1/rooms/{room_id}/versions/{pin_id}/restore` | Restore a pinned version as a new revision (managers, operators) *(rooms)* | yes |
| `DELETE /v1/rooms/{room_id}/versions/{pin_id}` | Delete a pinned version (managers of the room, operators) *(rooms)* | yes |
| `GET /v1/rooms/{room_id}/download` | What to download to take a room into a folder (resumable) *(rooms)* | yes |
| `GET /v1/rooms/{room_id}/versions/{pin_id}/download` | What to download to take a pinned version into a folder (resumable) *(rooms)* | yes |
| `POST /v1/assets/held` | Of these digests, which ones this node holds for you *(assets)* | yes |
| `GET /v1/admin/store-check` | When each file was last read again and found whole (operators) *(node)* | yes |
| `POST /v1/admin/store-check/run` | Read files of the store again now, within a bound (operators) *(node)* | yes |
| `GET /v1/admin/repairs` | The repairs of this node's rooms, and the files they keep closed (operators) *(node)* | yes |
| `GET /v1/admin/problems` | The node's register of problems, grouped (operators) *(node)* | yes |
| `GET /v1/admin/problems/export` | The register of problems in one file (operators) *(node)* | yes |
| `GET /v1/admin/problems/{case}` | One problem, with its trace (operators) *(node)* | yes |
| `POST /v1/admin/problems/{case}/resolve` | Mark a problem resolved (operators) *(node)* | yes |
| `POST /v1/admin/problems/{case}/reopen` | Open a resolved problem again (operators) *(node)* | yes |
| `POST /v1/problems/report` | A tool reports an error to the node — only with the person's consent *(node)* | yes |
| `DELETE /v1/problems/consent` | Take the consent back: every error this person's tools sent is deleted *(node)* | yes |

### Versioning

**`/v1` is the stable contract.** Route names and payloads under it do not move:
3DR builds against this, and a path is the cheapest promise to keep. The
multi-client WebSocket work of **P3 may introduce a `/v2`**, and it should appear
*beside* `/v1` rather than replace it. An unprefixed API path is a 404, deliberately
— a silently-aliased route is one that vanishes at v2 and takes a client with it.

The one exception is `GET /health`, which also answers unversioned. A health probe
belongs to the infrastructure, not to the API: a Docker `HEALTHCHECK`, a Kubernetes
liveness probe and a Caddy upstream check must not need editing the day the API
version changes. Same function, same payload, nothing to keep in sync.

A missing optional dependency is **501 Not Implemented**, never 500: the request was
valid and this build simply cannot do that op. A client can degrade honestly from a
501 (that is exactly what EMStudio's map does when pyproj is absent) and cannot from
a 500.

`GET /docs` serves the interactive OpenAPI UI; `GET /openapi.json` is the contract
to hand to 3DR for P1.

## Auth (P1)

StratiGraph Server is a **resource server**: it never logs anybody in. A client gets an
access token from the shared Keycloak realm — the one Heriverse-Server already uses
— and sends it as `Authorization: Bearer <jwt>`. Every request is verified against
the realm's published JWKS; there is no session, which is what keeps the service
horizontally scalable.

**Everything under `/v1` requires a token. Both health routes do not** — a probe is
infrastructure, and a Docker `HEALTHCHECK` must not start failing the day auth is
switched on. `GET /health` reports `auth: "keycloak"` or `auth: "dev-no-auth"`, so
"is this deployment actually protected?" is one unauthenticated GET away.

### Environment

| variable | meaning |
|---|---|
| `TOKEN_ENDPOINT` | the realm's token endpoint, **already deployed by Heriverse-Docker**. The issuer and the JWKS URI are derived from it |
| `CLIENT_ID_em` | the audience this service accepts, following Heriverse's own `CLIENT_ID_<app>` convention |
| `OIDC_ISSUER` | explicit issuer, if you would rather not derive it |
| `OIDC_AUDIENCE` | explicit audience; wins over `CLIENT_ID_em` |
| `OIDC_JWKS_URI` | explicit JWKS URI; defaults to `<issuer>/protocol/openid-connect/certs` |
| `OIDC_REQUIRED_SCOPE` | space-separated scopes a token must carry (optional) |
| `EM_SERVER_ALLOW_ANON` | `1` to state the local open mode deliberately. **Ignored** when OIDC is configured |

The derivation is the alignment that matters: 3DR already sets `TOKEN_ENDPOINT`, so
StratiGraph Server must not ask for a second spelling of the same realm URL. Two variables
for one fact is how configurations drift until one of them is wrong. It works with
both Keycloak path styles (`/auth/realms/…` for ≤16, `/realms/…` for 17+) because
the endpoint's fixed suffix is stripped rather than the prefix guessed.

```bash
# the shared realm
TOKEN_ENDPOINT=http://keycloak:8080/auth/realms/heriverse/protocol/openid-connect/token
CLIENT_ID_em=em
```

### Three states, and the middle one is the point

* **enforcing** — issuer and audience known: `/v1` needs a valid token. 401 for
  missing / expired / badly signed / wrong issuer; **403** for a wrong audience or a
  missing scope, because that token is genuine and re-authenticating cannot fix it.
* **dev / no-auth** — *nothing* OIDC is set: P0 keeps working on a laptop, with a
  loud warning in the log and `auth: "dev-no-auth"` in `/health`.
* **misconfigured** — *some* of it set: the process **refuses to start**. A
  half-configured deployment that fell back to open would be a service everyone
  believes is protected, and that failure is silent, permanent, and found by the
  wrong person.

### What is still needed from 3DR

The end-to-end run against the real realm needs the shared configuration:
the realm's public URL as reachable from StratiGraph Server's container, a **client for
StratiGraph Server** in that realm, and — the one that bites — an **audience mapper** on it,
because Keycloak does not put a client's own id in `aud` by default. Without the
mapper a genuine token arrives with `aud: account` and is correctly refused with a
403. See the mail-spec to Romano (realm + bucket + routing).

**And a second client, which is a different thing.** The one above is the
RESOURCE server — the audience a token is validated *for*. A person signing in
from a browser needs a **public client** (PKCE, no secret), `em-console`, with a
valid redirect URI for every page this node serves:

```
/em/home/*   /em/tools/*   /em/studio/*   /em/read/*
```

(Since 11 November 2026 the house is `/em/home/`; `/em/admin/` and `/em/work/`
redirect to it and sign nobody in, and `/em/rooms/` is gone. A realm that still
lists them is not wrong — a spare URI is not a defect — but one WITHOUT
`/em/home/*` refuses the sign-in with «Invalid parameter: redirect_uri».)

Measured on 7 September 2026, the realm in `docker-heriverse` carries one client,
`heriverse`, and no `em-console` — so today no StratiGraph page can sign anybody
in on that node, and it is not a matter of the two pages added on 6 September.
The deploy-time preflight in `heriverse-ansible` refuses the run and prints the
URIs ready to paste; it does not write them, because an identity provider must
not be writable by the thing it authenticates.

## Run it

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'          # + '.[all]' for TTL and reprojection

# the sibling CHECKOUT, while the language and the service move together —
# this is what a developer here wants, and what the dev stack mounts
.venv/bin/pip install -e ../s3Dgraphy
# …or the published wheel, for a run that does not track the library:
# .venv/bin/pip install 's3dgraphy[geo,rdf]==1.6.0.dev25'

.venv/bin/uvicorn app.main:app --reload --port 8000
curl -s localhost:8000/health | python3 -m json.tool
```

A healthy local run answers `"auth": "dev-no-auth"` and two `memory` stores —
correct for a laptop, and *said out loud* rather than assumed. For the same
service with a real identity provider and a real object store next to it, use the
[dev stack](dev-stack/README-DEV.md).

Without s3dgraphy importable the app refuses to start and says how to fix it —
deliberately, because a service that boots and then 500s on every request is worse
than one that does not boot. (For a quick run against a checkout without
installing: `PYTHONPATH=../s3Dgraphy/src .venv/bin/uvicorn app.main:app`.)

### Docker

```bash
docker build -t StratiGraph Server .
docker run --rm -p 8000:8000 StratiGraph Server
curl -s localhost:8000/v1/health | python3 -m json.tool
```

Nothing to mount: the image installs `s3dgraphy[geo,rdf]==1.6.0.dev25` from PyPI
(the version is written once, in `pyproject.toml`; the Dockerfile default and the
dev-stack anchor are copies a test keeps equal) and that is sufficient — verified in a real container (see below). To develop against a
checkout instead, mount it and point `PYTHONPATH` at it:

```bash
docker run --rm -p 8000:8000 \
  -v /path/to/s3Dgraphy/src:/opt/s3dgraphy-src:ro \
  -e PYTHONPATH=/opt/s3dgraphy-src StratiGraph Server
```

The image carries the optional engines by default (rdflib, pyproj): a service whose
`/reproject` answers 501 is a support ticket waiting to happen, and pyproj bundles
PROJ in its wheel so this needs no system GDAL. One uvicorn worker per container —
replicas are the orchestrator's business, and a process count baked into an image
is a decision taken in the wrong place.

> **Why the pin is spelled `s3dgraphy[geo,rdf]==1.6.0.devN`** (dev25 today) — three lessons, each
> learned from a build that failed:
>
> * `s3dgraphy>=1.6` matches **nothing** while 1.6 is a dev series: PEP 440 will not
>   resolve a pre-release unless the specifier names one. The build died at pip.
> * **dev12 is the first release shipping `s3dgraphy/api.py`**, the surface this
>   whole service wraps. Anything older starts and fails the import (it says so, on
>   purpose).
> * The extras are **not** optional here in practice: dev11 predated `[geo]`, so
>   `s3dgraphy[rdf,geo]` installed rdflib and silently skipped pyproj — pip warns
>   about an unknown extra, it does not fail — and the container answered
>   `reproject: false`. dev12 declares both, so the pin alone is now enough and the
>   Dockerfile no longer names rdflib/pyproj separately.

## L'immagine, e il passo che nessun workflow può fare

L'immagine si pubblica su GHCR **su tag**, con
`.github/workflows/immagine.yml`. Su ogni release:

```
git tag v1.2.3 && git push origin v1.2.3
```

Il workflow costruisce `linux/amd64` e `linux/arm64` (PSNC è amd64, il nodo di
campo è un Raspberry arm64), scrive il **digest** nel sommario del job — che è
l'unico nome che identifica davvero un'immagine, perché un tag si può muovere —
e finisce con una tirata **anonima**.

La versione di s3Dgraphy da installare NON ha un default: il `Dockerfile`
rifiuta di costruire senza, e il workflow fa lo stesso. Va messa una volta in
**Settings → Secrets and variables → Actions → Variables**, con nome
`S3DGRAPHY_VERSION`; oppure si passa a mano lanciando il workflow.

### Rendere PUBBLICO il pacchetto — a mano, una volta sola

**Al primo push GHCR crea il pacchetto PRIVATO.** Il workflow diventa verde, il
push è riuscito davvero, e chi deve specchiare l'immagine non può tirare
niente.

Non si può automatizzare, e non è un'opinione: misurato il 22 settembre 2026
con il token di `gh`, l'API REST non ha nessuna rotta per cambiare la
visibilità di un container package —

```
GET   /orgs/{org}/packages/container/{nome}     → 404 «Package not found.»
                                                   (documentation_url della rotta:
                                                    la rotta ESISTE)
PATCH /orgs/{org}/packages/container/{nome}     → 404 «Not Found»
                                                   (documentation_url generico:
                                                    il verbo non è instradato)
```

cioè la stessa risposta che dà una rotta inventata. Quindi è un passo di E.D.,
e questi sono i clic:

1. la pagina del pacchetto — dal repo, colonna destra, **Packages**, oppure
   `https://github.com/orgs/<org>/packages`
2. **Package settings** (in alto a destra della pagina del pacchetto)
3. in fondo, **Danger Zone** → **Change package visibility** → **Public** →
   si riscrive il nome del pacchetto per confermare
4. e, sempre in Package settings, **Manage Actions access**: il repository che
   pubblica dev'essere elencato con permesso *Write* (il primo push lo aggiunge
   da solo; vale la pena guardarlo)

Poi, dalla propria macchina e senza aver fatto login:

```
./scripts/verifica-tirata-anonima.sh ghcr.io/<org>/<immagine>:v1.2.3
```

che è lo stesso script che il workflow esegue come ultimo passo.

*(I quattro clic sono l'interfaccia di GitHub come è documentata: non li ho
verificati con gli occhi, perché non esiste ancora nessun pacchetto da guardare.
Il resto di questa sezione è misurato.)*

## Tests, and how this is verified

```bash
.venv/bin/python -m pytest -q      # 118 passed, 2 skipped (stack up)
```

Ten of those skip instead of failing when the dev stack is **down** — they are the
ones that talk to a real S3 store (RustFS), and they say so by name. A skip means *not
measured*, never *passed*.

The tests skip rather than fail when an optional dependency is absent, and the
inverse tests (501 without rdflib / without pyproj) run in that case instead — so
the suite is meaningful in both builds.

Beyond the endpoints, two properties are pinned: that `/export-ttl` returns
**byte-for-byte** what `api.project_ttl` returns (the moment a service reshapes a
result, "the same API over HTTP" stops being true), and that the app imports nothing
from s3Dgraphy but `api`. Since 29 December 2026 the Turtle starts with three comment
lines — which s3dgraphy wrote it, and that it is read well only from 1.6.0.dev252 on
(see `docs/REST-API.md`, «A study in its room after s3Dgraphy dev253») —, and the
byte-for-byte comparison is of what follows them.

**Checked in a real container** built from this Dockerfile, with **nothing mounted**
— PyPI dev12 only:

```
GET  /v1/health      s3dgraphy 1.6.0.dev12, capabilities: validate ✓ export_ttl ✓
                     reproject ✓ resolve_authority ✓
GET  /health         200 — the unversioned probe answers the same
POST /v1/reproject   lon 14.999999999999982, lat 41.99999995659526
POST /reproject      404 — an unprefixed API route is not aliased
POST /v1/export-ttl  7457 bytes, text/turtle, filename="portamarina_lite.ttl"
```

and the same TTL three ways, byte for byte:

```
the endpoint, in the container            7457 bytes
api.project_ttl, in the same container    7457 bytes   → identical (no logic added)
em-bridge, running the s3Dgraphy checkout 7457 bytes   → identical (dev12 == checkout)
```

The reprojection number is worth its own line: easting 500 000 in UTM zone 33 **is**
the zone's central meridian (15°E) by definition, not by table lookup — so `lon
15.000…` from inside the container is also proof that pyproj's PROJ data travelled
with the wheel.

The reprojection number is worth its own line: easting 500 000 in UTM zone 33 **is**
the zone's central meridian (15°E) by definition, not by table lookup — so `lon
15.000…` is also a proof that PROJ found its datum data.

## Roadmap

**Where this is: P0–P4.5 are in and measured.** The phases are kept by number
because the rest of this repo, and the reports under `.claude/wip/reports/`,
refer to them that way.

| phase | what | state |
|---|---|---|
| **P0** | the read API over s3Dgraphy — validate, export-ttl, reproject, resolve-authority | **done** |
| **P1** | **Keycloak** bearer auth on the shared realm; **ORCID** as the identity a room grants a role to | **done**, running against a real realm on the dev stack |
| **P2** | **S3 assets** (RustFS), content-addressed by sha256, with the IIIF image layer reading the same bucket | **done** |
| **P3** | **the room relay** — the WIRE 2 envelope, five idempotent ops, snapshots, presence | **done**. The conflict policy landed as convergence by merge, not the one-host-per-session ADR-002 allowed for |
| **P4** | **deployment** (WP6) — the dev stack is arranged like production; the Ansible role lives in `heriverse-ansible` | **done on the dev stack**; an institutional host is the open half |
| **P4.2 · P4.5** | one room, one live graph; the register, ACLs, roles, groups and invites; the front door split by verb; the node map | **done** |

**What is actually open.** Each of these has a design note behind it rather than
a ticket, because each carries a decision that is not ours alone to make:

* **an institutional host** — ops, and a realm this project does not own. The
  deploy-time preflight in `heriverse-ansible` refuses rather than writing it,
  on purpose: an identity provider must not be writable by the thing it
  authenticates.
* **versioning of the published** — a study is a series, and a version is a
  number *and* a checksum.
* **who signs a published version** — presence, property and authorship are
  three different questions, and only the first two live on this node.
* **two verbs that do not exist yet**, both named inside a refusal rather than
  invented on the spot: re-pointing a declared room at another container, and
  forking a published study.

The mini-plan (`Regia_EM/StratiGraph Server-mini-plan.md`) describes the **full**
surface this service will eventually expose. Most of it is now here — the
resource ops, the asset store, the room relay, `georeference_scene`. What is not
(the DTC bake/detach path, the narrative generation seam) is listed there rather
than stubbed here, because a placeholder endpoint gets called.

## License

GPL-3.0-or-later, as the rest of the EM toolchain.
