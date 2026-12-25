# Cheat-sheet — run the stack & connect EMtools to the object store (RustFS)

Quick reference. The full explanation is in [`README-DEV.md`](README-DEV.md); this
is the "what do I type" version, plus the one thing it does not cover: pointing
**EMtools (Blender)** at the local object store.

> ## Where you start again: **`/em/`** (since 11 November 2026)
>
> — [`https://em.localhost:8443/em/`](https://em.localhost:8443/em/)
>
> That is the node's showcase: what this node is and what runs on it, composed
> from `/v1/node`. **Sign in** (top right) and you are in the house,
> [`/em/home/`](https://em.localhost:8443/em/home/) — your rooms, and for an
> operator the node's own sections (people, storage, lifecycle). What you install
> on your computer is [`/em/tools/`](https://em.localhost:8443/em/tools/).
> `/em/admin/` still leads to the house (301); `/em/rooms/` is gone.
>
> On the institutional node `/` belongs to Heriverse
> (`role/templates/Caddyfile.j2` opens with `redir / /a/heriverse`), so the
> showcase is `/em/` **there too** — worth knowing rather than discovering. Here
> `/` redirects to it.

## 1 · Launch every service at once

```bash
brew install colima docker docker-compose      # once
cd stratigraph-server/dev-stack
cp .env.dev.example .env.dev                    # once
./fcn-up.sh                                      # ← the whole stack, in one go
./fcn-up.sh --demo                               # …and POPULATE it: images, rooms, studies (idempotent)
```

`fcn-up.sh` starts **Colima** by itself, then brings up, behind Caddy on
`https://em.localhost:8443`:

| service | where | notes |
|---|---|---|
| **RustFS** (S3) | API `:9000`, console `:9001/rustfs/console/` | bucket `em-assets` auto-created; keys `RUSTFS_*` in `.env.dev`. |
| **Keycloak** | `:8085` and `…:8443/auth` | realm `em-dev`; ONE public issuer (https, through Caddy) whichever door you use — see `keycloak/README.md` |
| **Cantaloupe / IIIF** | `:8182` | reads the SAME bucket, key = asset sha256 |
| **Postgres** | `:5433` (`em`/`em`, db `em_documents`) | the room documents — one row per `(project_id, revision)`. Bodies stay in RustFS; the oplog stays in `em_data` |
| **StratiGraph Server** | via Caddy `/em/v1` | the room API |
| **StratiGraph Catalog** | `:8010` | the register (published studies) |
| **NodeODM** | `:3010` (its own dashboard) | **started by `fcn-up.sh`** since 23 Dec 2026 — off with `NODEODM_ENABLED=false`, see §1-bis |
| **Field assistant** | via Caddy `/chat` | the PWA — https on the shared origin, which is what gives a **phone** its camera, microphone and GPS |
| **EMStudio (dev)** | via Caddy `/em/studio/` and `/em/read/` | Vite on the **host** (`:5173`), not a container: `fcn-up.sh` runs `npm run dev` in `../EMStudio/frontend` when the checkout and its `node_modules` are there (`fcn-install.sh` prepares both), skips it silently otherwise, and never starts a second one. `--no-studio` leaves it off; `fcn-down.sh` stops it. Log: `dev-stack/emstudio-dev.log` |

Health: `https://em.localhost:8443/em/v1/health`. First run takes a few minutes
(image build); after that a full `up` is **~15 s**.

## 1-bis · The photogrammetric engine — on by default

**Since 23 December 2026 (E.D.) the engine is part of the stack on every node**
— the field Mac and the institutional Pi alike — so nobody has to remember to
turn it on. `./fcn-up.sh` pulls `opendronemap/nodeodm:3.6.2` and starts it with
the rest; `./fcn-down.sh` stops it with the rest. Production (the Ansible role,
`nodeodm_enabled: false`) is unchanged.

**What it costs in disk:** the image is **2.8 GB on disk** (≈ 0.8 GB to
download), plus a working area that grows by a GB or two per reconstruction
until the cleanup window (`NODEODM_CLEANUP_AFTER`, 60 minutes) sweeps it.

**To switch it off** on a machine without that room, one line in `.env.dev`:

```bash
NODEODM_ENABLED=false
```

then `./fcn-up.sh`. The server says *off by choice* (not *unreachable*), and the
scripts neither pull nor start the container — an engine already there is
removed (`--scale nodeodm=0`). By hand, outside the scripts:

```bash
docker compose --env-file .env.dev -f docker-compose.dev.yml up -d --scale nodeodm=0
```

One job at a time (`--parallel_queue_processing 1`), and ODM capped at one
thread per job (`--max_concurrency`, `NODEODM_MAX_CONCURRENCY=1`, what was
measured on the Pi 5: 18 photos in 13 minutes) — raise it on a bigger machine.
With `--offline` and the image not yet on the machine, `fcn-up.sh` leaves the
engine down for that run and says so, instead of failing the whole node.

Then the end-to-end walk, against the real engine:

```bash
python dev-stack/smoke_photogrammetry.py --images ~/photos/US12 --wait 1800
```

> **Why it used to be opt-in, measured 2026-08-29** (it is on by default since
> 23 Dec 2026; the switch above is for the machines this paragraph describes).
> NodeODM was **2.62 GB on disk**, and by
> default it keeps finished *and failed* tasks for **48 h**. On a Colima VM with a
> 19 GB root already holding ~16 GB of other projects' images, the stack and the
> engine did not both fit — the pull, and then the server's own rebuild, died on
> `no space left on device`. Both halves are handled: the size by the switch
> (`NODEODM_ENABLED=false`; until 23 Dec 2026, `profiles: ["engine"]`) and the growth is bounded
> (`--cleanup_tasks_after`, `NODEODM_CLEANUP_AFTER=60` minutes — the engine sweeps
> at boot and hourly). If a node still runs out of room, grow the VM rather than
> shrinking the window — `colima stop && colima start --disk 120` keeps the
> volumes. Note the trade-off of a short window: after it, the engine deletes the
> task, so its `all.zip` is gone and `GET /task/{uuid}/info` 404s. Safe for us —
> the connector publishes the produced bytes to the object store *before* writing anything to
> the graph — but raise `NODEODM_CLEANUP_AFTER` on a node where somebody
> re-downloads runs from NodeODM's own dashboard.

## 1-ter · Point StratiField at a room

**StratiField** is the name of the field assistant; in the compose and in the
settings below it still answers to `chatbot`, which is a nickname a program
reads. Its checkout lives in `../../stratigraph-stratifield`, or wherever
`STRATIFIELD_DIR` says.


**A scribe per person, per room** (`stratigraph-stratifield/app/scrivani.py`). The
assistant no longer writes into a room with one node-wide token: each person who
writes gets their own scribe, built with **their** token on their first request
for that room, so in the room the author is whoever wrote and the permissions are
theirs. Nothing about "where" is configured on the node — the browser holds the
place and sends it with every request.

How a person sits down — what StratiField does after the browser login, and what
you can do by hand:

```bash
# 1 · sit: the door answers with YOUR role in that room (403 with the room's own
#     sentence if you are not a member; 502 if the room does not answer)
curl -sk -X POST -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  https://em.localhost:8443/chat/v1/room \
  -d '{"server":"https://em.localhost:8443/em","room":"tavolo-2026-10-12"}'
# → 200 … "role":"editor","seated":true,"message":"Scrivo nella stanza «…» … a nome tuo."

# 2 · every request after that carries the place in two headers
curl -sk -H "Authorization: Bearer $TOKEN" \
  -H 'X-StratiGraph-Server: https://em.localhost:8443/em' \
  -H 'X-StratiGraph-Room: tavolo-2026-10-12' \
  https://em.localhost:8443/chat/v1/room
```

`$TOKEN` must name the `em-chatbot` audience (StratiField checks it) and the
server must be one the node named in `EM_ROOM_SERVERS` — the person's token is
presented to no other (the compose maps the public `…/em` to the internal
`http://stratigraph-server:8000`).

**What `EM_STRATIFIELD_TOKEN` still does.** It seats the **node** — a headless
service with no person behind it — in `EM_STRATIFIELD_ROOM`. Measured on 12 October:
with it in the environment the presence shows the node (e.g. «Test editor B»), but a
card filed from a browser **without** the person's token and the two headers is
refused with *«Non posso scrivere senza sapere chi sei: serve un'identità
verificata.»* The node's token is the node's presence, not a signature for the
people using it. It is still started the same way, when you want it:

```bash
cd stratigraph-server/dev-stack
EM_STRATIFIELD_SERVER_URL=http://stratigraph-server:8000 \
EM_STRATIFIELD_ROOM=cantiere-demo \
EM_STRATIFIELD_TOKEN="$(./token.sh)" \
  docker compose --env-file .env.dev -f docker-compose.dev.yml \
    up -d --force-recreate stratifield
```

A JWT in `.env.dev` would be a credential dressed up as configuration, which is
why the token comes from the shell for that run and expires with it.

**The proof without hands.** Since 12 October the dev realm puts `em-chatbot` on
the `em-server` client too (`keycloak/README.md`), so one `token.sh` token opens
both the room and `/chat/`:

```bash
curl -sk -H "Authorization: Bearer $(./dev-stack/token.sh --user=editor)" \
  -H 'X-StratiGraph-Server: https://em.localhost:8443/em' \
  -H 'X-StratiGraph-Room: tavolo-2026-10-12' \
  https://em.localhost:8443/chat/v1/room          # → 200, "role":"editor"
```

That needs the realm re-imported once (Keycloak recreated, new signing keys):

```bash
cd stratigraph-server/dev-stack
docker-compose --env-file .env.dev -f docker-compose.dev.yml up -d --force-recreate --no-build keycloak
```

Until then — or on a stack whose realm predates it — the same proof runs with the
short-lived client, which already carries both audiences:
`DEV_CLIENT_ID=stratifield-breve ./dev-stack/token.sh --user=editor` (60 s tokens:
mint one per command).

## 1-quater · The dev loop is not lost

The assistant still runs alone, which is the loop worth keeping:

```bash
cd stratigraph-stratifield && .venv/bin/python -m uvicorn app.main:app --port 8020 --reload
```

The page derives its API base and its service-worker scope from **its own
document URL**, so the same file works at `http://localhost:8020/` and at
`https://em.localhost:8443/chat/` with nothing configured. On a phone, though,
only the second one has a camera: `localhost` is a secure context, `http://<lan
ip>:8020` is not.

## 1-quinquies · ORCID on the dev node, and EMStudio desktop

The node's «Sign in with ORCID» needs an ORCID client in the realm; without one,
`/v1/auth-config` says `"orcid_idp_ready": false` and EMStudio shows the way
closed, with the reason. To open it (E.D.; the full story is in
[`keycloak/README.md`](keycloak/README.md), «Il nodo di sviluppo che parla con
ORCID»):

1. orcid.org › Developer Tools › `APP-DBYSPGP676HKN8OE` › add the redirect URI
   `https://em.localhost:8443/auth/realms/em-dev/broker/orcid/endpoint`
2. in `.env.dev` (never in a committed file):

   ```
   ORCID_CLIENT_ID=APP-DBYSPGP676HKN8OE
   ORCID_CLIENT_SECRET=<the secret>
   ORCID_ISSUER=https://orcid.org
   ```
3. recreate Keycloak WITH the env file (the realm is re-imported, new keys):

   ```bash
   cd stratigraph-server/dev-stack
   docker-compose --env-file .env.dev -f docker-compose.dev.yml up -d --force-recreate --no-build keycloak
   ```
4. `curl -sk https://em.localhost:8443/em/v1/auth-config` → `"orcid_idp_ready": true`

**EMStudio desktop** signs in to this node with the redirect
`org.extendedmatrix.emstudio:/oidc-return` (in `em-console` since 3 October,
with the webview origins `tauri://localhost` and `http://tauri.localhost`). A
Keycloak started before that needs the same recreate as step 3. In EMStudio:
Settings › Sync › «Your StratiGraph node» = `https://em.localhost:8443/em`.

## 2 · Colima is the intended runtime

The stack is written for **Colima** (`fcn-up.sh` runs `colima start --cpu 4 --memory 8`);
`docker` is only the client — without Colima (or Docker Desktop) there is no daemon.
If `docker ps` fails, run `docker context use colima`. Alternatives exist (Docker
Desktop — mind the org licensing; OrbStack; Podman) but the scripts assume Colima.

## 3 · Connect EMtools (Blender) to the local object store (RustFS)

EMtools promotes an asset **in-process via s3Dgraphy** (`promote_resource_to_s3`
→ `api.ingest_s3_resource`), and s3Dgraphy's S3 backend reads the
**Heriverse-aligned `S3_*` env vars** (`s3_backend.S3Config.from_env`). So launch
Blender from a shell that carries them, pointing at the dev-stack RustFS:

```bash
export S3_ENDPOINT=http://localhost:9000        # http:// = insecure (dev)
export S3_ACCESS_KEY_ID=<RUSTFS_ACCESS_KEY from .env.dev>
export S3_SECRET_ACCESS_KEY=<RUSTFS_SECRET_KEY from .env.dev>
export S3_BUCKET=em-assets                       # the SAME bucket server + Cantaloupe use
# optional: S3_PREFIX, S3_REGION, S3_FORCE_PATH_STYLE (default true)
/Applications/Blender.app/Contents/MacOS/Blender
```

Then in EMtools ▸ **Resources** ▸ "Object store (S3)" ▸ **Promote to object store**:
the local bytes go up content-addressed, and the LinkNode locator is repointed to
the returned `s3_uri` (one ID space, FS ↔ S3). Needs the `s3` extra (boto3) in
Blender's Python, else `MissingDependency`. Inspect the object at the RustFS console
`http://localhost:9001/rustfs/console/`.

> **Direct vs gated — read this once.** This `S3_*` path writes **straight to
> the object store**, which is fine for local single-user work but **bypasses the StratiGraph Server
> gate** (per-room ACL + per-asset DTC). The shared / production path goes through
> StratiGraph Server, which enforces rights before the object store. Use the direct path for
> local dev; do not wire it into a shared node.
