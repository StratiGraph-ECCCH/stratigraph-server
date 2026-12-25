# The node's store (*la scorta*), and the training paths it serves

*StratiGraph Server · written for whoever runs a node that must work without a
network, and for whoever builds a page that studies on a node. The answers on
this page were run on 24 December 2026 against this server on `127.0.0.1`
(a field node, an empty store), abridged where they say so. For the clickable
reference, open `/docs` on any node and look under the tags **training**,
**meta** and **node**.*

## Why a node keeps a copy

On the web the training paths of EMStudio do not download: they are there,
because one is online. On a node in the field they are not, unless the node
took them. Measured on 23 December 2026: from EMStudio's page the paths did not
open at all — opening and checking went through the desktop's bridge, and a
page cannot read GitHub's release files (they carry no CORS headers). And
`GET /v1/vocab/installed` answered `installed: []` while the central catalogue
knew two packages: the door was there, the shelf was empty.

So the node keeps a **store** (*scorta*) of StratiGraph's public resources, fills
it by itself, and serves it with the same shapes the desktop's bridge uses.

## The one list

What enters is said by **one list**, `scorta.json`, which lives in EMStudio
(`docs/scorta.json`) and is copied into this repository by `./sync-scorta.sh`
(`app/vendor/scorta/scorta.json`). The node refreshes its copy from the network
(`EM_SCORTA_LIST_URL`) and never writes one of its own: two lists of the same
thing are how, a month later, nobody knows which one is in charge.

Each item of the list has an id, a kind, the address of its catalogue, its
licence, whether it travels, its weight, and a state: `built` (the node takes
it), `planned` (designed, not taken yet), `outside` (on its own road — the AI
models of `models.yaml`, the map tiles).

**Never**: vocabularies of tier C (they do not leave the node they belong to and
are not downloaded), private repositories (em-academy, the teacher's notes, the
solutions), anything under embargo.

## How it fills

* **In the background, never in the middle of the start.** The node starts
  without a network, with the copy it has. The image carries the paths and the
  vocabularies of the day of its build (`app/vendor/scorta/seed/`), laid out on
  the first start, so a Raspberry Pi has them without ever having seen a
  network.
* **A field node (`EM_NODE_KIND=field`) takes everything by default**: at the
  start, and again at every return of the network (probed every
  `EM_SCORTA_PROBE_S`, 300 s). An **institutional** node does the same and keeps
  the copy fresh (`EM_SCORTA_FRESH_H`: 6 h, a field node 24 h). Another kind
  fills only when its manager asks. `EM_SCORTA_AUTO=0|1` overrides.
* **An interrupted download resumes** (`Range`) from the part it kept
  (`.partial/` in the store). **The sha256 is checked before** a new copy
  replaces the old one, and the old one stays until then: a package whose
  sha256 is not its catalogue's is not taken.
* **The disk is looked at before it is filled.** `EM_SCORTA_RESERVE_MB` (2048,
  and at least a tenth of the disk) stays free, because the field's
  photographs and models always come first: the store is a service, the
  excavation's data are the work. Light things first, in the list's `order`;
  installers last.
* Every address the node downloads comes from the list. A request names an
  item of the list (`training`, `training:<id>`, `vocabularies:<id>`), never an
  address.

Where it lives: `EM_SCORTA_DIR`, by default `/srv/em-data/scorta` (the data
volume of the image). The vocabularies go where every vocabulary of the node
goes, `EM_VOCABULARIES_DIR` (see `VOCABULARIES-API.md`).

## The doors

Reading is public, as the vocabularies of tiers A and B are; updating is the
node's managers'. Every JSON answer of `/v1/training/*` carries `engine`, the
version of EMStudio's engine: a page tells a node that serves the contract from
an older one by that word (a 404 *without* it means «an old node»).

### `GET /v1/training/catalog`

em-training's `catalogo.json` as the node holds it. Each `url` points at this
node — absolute when the node has a public name (`EM_PUBLIC_BASE`), otherwise
relative to the catalogue — and `origin_url` says where the package was
published. `newer` appears when the network has a release that has not arrived.

```json
{"paths": [{"id": "vr2dch-2027",
            "title": {"it": "Extended Matrix, l'ABC", "en": "Extended Matrix, the ABC"},
            "em": "1.6", "lessons": 4, "url": "vr2dch-2027.emtraining",
            "release": "training-2026-12-23",
            "sha256": "c41c9095e0ef575b2aa782035aad4f9efe4442724b51ea8d9bb474785fd0cabf",
            "origin_url": "https://github.com/ExtendedMatrix/em-training/releases/download/training-2026-12-23/vr2dch-2027.emtraining"}],
 "taken_at": "2026-12-24T20:59:25+00:00", "source": "node", "engine": "1.1.0"}
```

### `GET /v1/training/{pid}.emtraining`

The package, byte for byte as it was published (32 024 bytes for the ABC). An
unknown id: `404 {"ok": false, "code": "unknown_id", "engine": "1.1.0"}`.

### `POST /v1/training/open` and `POST /v1/training/check`

The bridge's `/training/open` and `/training/check`, answered by the same file:
EMStudio's `tools/em_training.py`, taken as it is (`app/vendor/training/`). The
body of `open` is `{id, sha256?}` — a path of this store, both sha256 checked —
or the bytes of a package somebody brings (a zip, up to 64 MB: an upload, not a
download). **An address is refused**:

```text
POST /v1/training/open  {"url": "http://169.254.169.254/x"}
→ 403 {"ok": false, "error": "this node opens only the paths of its own store: ask by {id}",
       "code": "url_not_served", "engine": "1.1.0"}
```

A door that takes an address and goes to get it is a door that, from inside the
node's network, reaches places the caller from outside would not. The address
is decided by the list, never by the body of a request.

`check` takes `{doc, conditions, selected}` and, for a sealed step,
`{sale, bravo}`: the corrections stay sealed — the page sends fingerprints and
receives only the lesson's words for what was drawn.

The shapes are fixed by EMStudio's common fixture
(`app/vendor/training/training-contract.json`, 30 cases). To prove a node:

```sh
python app/vendor/training/training_contract.py replay \
  --base http://127.0.0.1:8000 --prefix /v1 --house node \
  --fixture app/vendor/training/training-contract.json \
  --package app/vendor/scorta/seed/training/vr2dch-2027.emtraining
# → {"house": "node", "cases": 30, "bad": []}
```

### `GET /v1/scorta`

What the store holds — and, above all, what did not arrive and why. A store
that is silent about its holes is a store nobody can trust. Abridged:

```json
{"ok": true, "engine": "1.1.0", "list": "scorta.json",
 "list_copy": {"source": "image", "written": "2026-12-25"},
 "node_kind": "field", "auto": true, "running": null,
 "taken_at": "2026-12-24T21:02:48+00:00",
 "items": [
  {"id": "training:vr2dch-2027", "kind": "training", "version": "training-2026-12-23",
   "bytes": 32024, "sha256": "c41c9095…", "state": "ok",
   "from": "https://github.com/ExtendedMatrix/em-training/releases/download/…"},
  {"id": "vocabularies:getty-aat-materials", "kind": "vocabularies", "version": "2026-11-18",
   "tier": "A", "bytes": 502787, "state": "ok"},
  {"id": "vocabularies:iccd-ra-materia", "kind": "vocabularies", "version": "2018-09",
   "tier": "B", "bytes": 45520, "state": "ok"},
  {"id": "phrasebook", "kind": "phrasebook", "version": "0.1.0", "from": "image", "state": "ok"}],
 "missing": [
  {"id": "list", "code": "not_found",
   "why": "https://raw.githubusercontent.com/ExtendedMatrix/EMStudio/main/docs/scorta.json answered 404 Not Found",
   "keeps": "the image's copy of the list"},
  {"id": "extensions", "code": "not_built",
   "why": "the list names it, the node does not take it yet (route designed: …)"},
  "… profiles, sheet-templates, manuals, installers, geoid-grids: not_built"],
 "excluded": [{"id": "tier C (does not leave the node and is not downloaded)",
               "why": "never enters the store"}, "…"],
 "elsewhere": [{"id": "ai-models", "why": "stays on its own road (models.yaml), not in this store"},
               {"id": "map-tiles", "why": "…"}],
 "space": {"free": 1234567890, "total": 9876543210, "reserve": 2147483648}}
```

The codes of `missing`: `unreachable` and `offline` (no network: `keeps` says
what is served instead), `not_found`, `http_error`, `interrupted` (the part is
kept and the next update resumes it), `sha256_mismatch` (not taken; the old
copy stays), `no_sha256`, `no_room` (it says how much it needed and how much
stays free), `bad_catalogue`, `not_installed`, `not_built` (the list names it,
the node does not take it yet).

### `POST /v1/admin/scorta/update`

The manager's «Update» (operators, as `/v1/admin/*`): `{}` for everything,
`{"id": "training"}` for an item, `{"id": "training:vr2dch-2027"}` or
`{"id": "vocabularies:iccd-ra-materia"}` for one entry. It answers what
`GET /v1/scorta` answers once the round is over. `400 bad_item` for anything
that is not an item of the list — an address included; `409 running` while
another round is going. In the console: **Resources**.

## Keeping the copy aligned

```sh
./sync-scorta.sh              # EMStudio, em-training beside this repository
git diff app/vendor/          # review, then commit
```

It copies the engine, the replay and the fixture, the list, and the seed the
image carries (each training package checked against its catalogue, each
vocabulary package of tiers A and B downloaded and checked; tier C never).
