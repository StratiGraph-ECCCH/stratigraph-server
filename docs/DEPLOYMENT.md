# Running a node

A node is switched on in one of three places. This page tells two of them in
full: **on your computer**, from the `dev-stack` folder of this repository — the
development node, and the same scripts that prepare a field node — and **on a
host**, the whole system behind one name, with the playbook. The third, **in an
institution's cluster**, is [`deploy/openshift/`](../deploy/openshift/README.md),
where the manifests are and where that road is told; what this page says about
the kind of node and about Keycloak's credentials holds there too. The two roads
a node's services come by (built from the code, or downloaded as published
images) are told once, in the first half, because they belong to the scripts
that switch a node on and not to the place it runs.

## The one setting that is the same everywhere — `EM_NODE_KIND`

Whichever road you take, a node **declares what kind it is**, and is then held to
that kind's safe defaults (`app/node_kind.py`). It is one setting with three
words, and it is a decision of the deployment: the console verifies it, it never
decides it.

| `EM_NODE_KIND` | what it is | what the server does with it |
|---|---|---|
| `personal` | one person's computer (also `EM_NODE_PROFILE=personal`) | the quietest defaults; nothing to manage |
| `field` | the Field Computing Node, often offline | warns while the trust list is empty (the team cannot arrive) and while test people are on |
| `institutional` | an institution's node, public name, ORCID sign-in | **refuses test people** whatever else says so, and gives no field passwords (nor offers one at its entrance) — except to the people its manager marks as **trial users** (1 Jan 2027), which it counts and declares in red |
| *(unset)* | `node` | works, and the console asks for the kind to be declared |

Where each road sets it:

* **on your computer** — `dev-stack/.env.dev` (the dev stack declares itself
  `field`);
* **on a host** — an Ansible variable, written into the service's environment by
  the playbook;
* **in a cluster** — the base ConfigMap declares `institutional`
  (`deploy/openshift/base/configmap.yaml`), and an overlay that needs another
  kind patches it (`deploy/openshift/overlays/*/kustomization.yaml`, the path
  `/data/EM_NODE_KIND`, as `overlays/portatile` does with `field`).

The kind shows in `/v1/node`, `/v1/health`, the console's bar and its *Node
health* panel; `GET /v1/admin/node-kind` lists what this node still lacks for
the kind it declares, in sentences rather than codes.

## On your computer — the development node

StratiGraph Server · the development node, for whoever runs a node on a laptop
to work, to test tools against it, or to show it. The field node on a Raspberry
Pi is the same software set up for the excavation: see
[the field node](https://github.com/StratiGraph-ECCCH/stratigraph-stratifield/blob/main/docs/FIELD-NODE.md), in
StratiField's manual. Everything about the stack beyond switching it on — the
prerequisites per platform, the trust of the certificate, the history of each
choice — is in [`dev-stack/README-DEV.md`](../dev-stack/README-DEV.md).

### What is running

The node is a set of programs, each in its own Docker container, started
together by one script. On a Mac they run inside Colima, the small virtual
machine that gives macOS a Docker. One node, one set of containers:

| Container | What it is |
|----|----|
| `em-dev-caddy` | The front door: https on port 8443, with the node's own certificate. |
| `em-dev-keycloak` | Who you are: sign-in with ORCID or with the node's password. |
| `em-dev-server` | The rooms: the live graphs, the relay of every change, the console. |
| `em-dev-stratifield` | StratiField, the field assistant for the phone. |
| `em-dev-catalog` | The catalogue of published studies. |
| `em-dev-cantaloupe`, `em-dev-rustfs`, `em-dev-postgres` | Images (IIIF), the file store (the bucket), the database. |
| `em-dev-nodeodm` | The photogrammetric engine, on by default since 23 December 2026 (see *The photogrammetric engine* below). |

Once started, the containers come back by themselves until you switch them off.
To see what is on:

    docker ps

The same node answers at three addresses, and they are not three nodes:

- `https://em.localhost:8443` — from this computer only;
- `https://<host>:8443` — from the other devices on the same network (see
  below);
- `http://localhost:8000` — the rooms server reached directly, without the front
  door; tools use it when they run on the same computer.

### Switching it on and off

All the commands are run from the `dev-stack` folder of the server:

    cd ~/Documents/GitHub/stratigraph-server/dev-stack

| Command | What it does |
|----|----|
| `./fcn-up.sh` | Switches the node on. The first time it builds the images (some minutes); after that it reuses them. |
| `./fcn-up.sh --offline` | Switches it on without building and without the EMStudio development server: two or three minutes, no network needed. The usual way after a restart. |
| `./fcn-up.sh 192.168.1.214` | Switches it on for the other devices of the network, at that address. The address is remembered: the next times `./fcn-up.sh --offline` is enough. |
| `./fcn-up.sh --demo` | Also fills it with demonstration studies, rooms and images. |
| `./fcn-down.sh` | Switches it off. Studies, rooms, files and accounts stay. |
| `./fcn-down.sh --colima` | Switches it off and frees the Mac's memory too. |
| `./fcn-down.sh --wipe` | Switches it off and **deletes everything**: studies, rooms, files, accounts and the certificate. Only for a fresh start. |

Every script explains itself, with examples:

    ./fcn-up.sh --help
    ./fcn-down.sh --help

```{warning}
**After every restart, sign in again.** On the development node the sign-in
service keeps its sessions inside its container, so they do not survive a
restart. A browser shows the sign-in page again; EMStudio shows *connection
lost* and retries forever — in its panel of the node, choose *Sign in as
another user*. StratiField on the phone asks for the signature again. The
field node keeps the sessions on disk and does not have this problem.
```

### From the code, or from the published images

The node can be started by two roads, and both are kept:

|  | **source** — for whoever writes the code | **images** — for a node that only has to run |
|----|----|----|
| Where the services come from | Built on this computer from the repositories side by side (`stratigraph-stratifield`, `stratigraph-catalog`, `EMStudio`…); a change to the code shows without rebuilding. | Downloaded ready-made from `ghcr.io/stratigraph-eccch`, for Intel and ARM machines alike (a Raspberry Pi 5 included). Nothing is built, and only `stratigraph-server` needs to be on the computer. |
| Compose files | `docker-compose.dev.yml` | `docker-compose.dev.yml` + `docker-compose.images.yml` |
| Forms (schede), EMStudio reader | From the checkouts beside it: `stratigraph-templates/templates` mounted as a development override, `EMStudio/frontend/dist` mounted. | Inside the images: the compiled schede vendored in the StratiField image, the reader built into the catalogue image (`/srv/em-reader-dist`). |
| s3Dgraphy | The version pinned once in `docker-compose.dev.yml` (the anchor `x-s3dgraphy-version`), or your own checkout with `--local-s3d`. | The wheel inside each image, the same version as the anchor. |
| EMStudio dev server (`/em/studio/`) | Started on the host if the checkout has `node_modules`. | Off (`--studio` still forces it if a checkout is there). |
| Docker Compose | Any version 2. | 2.24.4 or newer (`!override`): the scripts check it and say so. |

**Use `source`** when you are changing code in any of the repositories — the
whole point is that an edit shows without rebuilding an image. **Use `images`**
for a node that only has to *run*: the field node (`EM_NODE_KIND=field`, first
target a Raspberry Pi 5 8 GB on Raspberry Pi OS 64-bit), a demo machine, and
tomorrow the institutional node. The overlay knows nothing about hardware or
node kind.

The field node goes by images; every other node by source. To choose by hand,
add `--images` or `--source` to `./fcn-install.sh` and `./fcn-up.sh`, or write
`EM_NODE_ROAD=images` (or `source`) in `dev-stack/.env.dev`.

On the images road, `./fcn-install.sh` downloads the images as its last step —
do it at home, with the network — and `./fcn-up.sh` downloads them again (only
what changed) before switching on; `./fcn-up.sh --offline` starts with what the
computer already has. If the download fails the script says the likely reason:
no network, a version not yet published, or an image not made for this kind of
processor. The versions are written in one place,
`dev-stack/docker-compose.images.yml`: its three `image:` lines, never `latest`.
Raising one is editing that line. Each tag exists on GHCR only after the
`immagine` workflow of its repository has run (it publishes `1.6.0-dev.N` from
`version = "1.6.0.devN"` in `pyproject.toml`).

`tests/test_la_strada_delle_immagini.py` holds the road to its promise: no
service with `build:`, no `../` mount, every data volume still in place, every
tag explicit. *Decided by E.D. on 1 November 2026: both roads stay alive.*

### Reaching it from the phone

The phone must be on the same Wi-Fi as the computer, and it must trust the
node's certificate once (the certificate file is created by `fcn-up.sh`; on an
iPhone, open it, install the profile, then enable it in *Settings → General →
About → Certificate Trust Settings*).

The computer is reached by **name** (`my-mac.local`) or by **address**
(`192.168.1.214`). The name is nicer and survives a change of address, but many
home and office routers do not let these names through: Safari then says it
*cannot find the server* even though the computer answers. In that case use the
address:

    ./fcn-up.sh 192.168.1.214

and ask the router to always give the computer the same address (usually called
*DHCP reservation* or *static lease*). Find the address with
`ipconfig getifaddr en0` on a Mac, `hostname -I` on Linux.

The quickest way onto the phone is the **QR code** of a room: in *Your rooms*,
the *On the phone* button of each room shows it. Frame it with the phone's
camera and StratiField opens in that room.

On the Mac itself, keep using `em.localhost` in EMStudio. Recent versions of
macOS ask an app for permission before it contacts an address of the local
network (*System Settings → Privacy & Security → Local Network*), and EMStudio
may not have it yet; `em.localhost` stays inside the computer and does not need
it.

### Cleaning up rooms

The node's address opens its door and, after signing in, its house. For an
operator the house has, under *Your rooms* and *Tools*, the sections of the
node: *Rooms*, *People*, *Groups*, *Permissions*, *Transfers*, *Memory and
bucket*, *Trash*, *Node health*. Rooms are cleaned up in *Rooms*.

- The chips on top filter the list: *Active*, *Archived*, *Implicit*. Implicit
  rooms are those nobody declared — usually the automatic tests made them. A
  banner offers to delete them all at once.
- Tick the rooms on the left (the box in the header ticks all the listed ones).
  A bar appears with what can be done to all of them together: *Archive*,
  *Restore*, *Into the trash…*. The choice survives a change of filter.
- Removing puts the rooms in the **trash** for 30 days. A room in the trash no
  longer opens and leaves every list, but nothing of it is touched: its owner or
  the operator takes it back, as it was, from *Trash*. After 30 days the node
  deletes it with its em.json, its revisions, its members and its invitations;
  its files stay in the bucket and become orphans if no other room cites them.
  *Delete now…* in *Trash* does the same at once, after you type the room's
  name.
- Orphan files go through the same trash, from *Memory and bucket*.
- **Operations in bulk.** Over 20 rooms, or 5 GB of files, removed by the same
  person within an hour, the node asks for one more confirmation: the console
  makes you type *IN BULK* and the number. The node counts, not the page, so the
  threshold holds for a script too.
- Archiving deletes nothing: the room stays readable and can be restored.

Clicking a row opens the room on the right, with its people, invitations,
visibility, memory and lifecycle.

### When something does not answer

| What you see | What to do |
|----|----|
| The phone says *node absent*, Safari *cannot find the server* | The name `.local` does not get through the router: switch the node on at the address (above). |
| EMStudio: *connection lost — retry* | The node was restarted: *Sign in as another user* on that node. |
| EMStudio: *does not answer* for an address like `192.168.…` | Probably the *Local Network* permission of macOS. On the same Mac, use `em.localhost:8443`. |
| Sign-in fails with *Invalid parameter: redirect_uri* | The page was opened at an address the node was not started for. Use the address shown at the end of `./fcn-up.sh`, or restart it with yours. |
| Nothing answers at all | `docker ps`: if the list is empty, `./fcn-up.sh --offline`. |

---

## A model on the node — optional, and honest about its size

A node can offer models (`GET /v1/models`, `POST /v1/ask`), and it offers the
ones its manager lists in a file of their own — the same shape as the list of
accredited people. The entries say where each model runs and whether it is
**validated**, and only a validated one that runs on this side of the
ecosystem is sovereign. Nothing of this is required: a node with no list says
so and goes on doing everything else.

**Where the model actually runs is your choice, and the stack does not force
one.** If there is already an Ollama on the machine, the list points at it and
nothing else is needed. If there is not, the stack carries one, switched off
by default:

```bash
docker compose --profile modello up -d ollama
docker compose exec ollama ollama pull ministral-3:8b
```

…and the list then names `http://ollama:11434/v1` instead of the machine's own
address. It works the same on both roads, from the code and from the published
images.

**The size is where expectations are set, so here is the measurement rather
than a promise.** A model of eight billion parameters, quantised, wants about
six gigabytes of memory and answers a short request in a few seconds on a
laptop. On a small field computer — a Raspberry Pi 5 — the same model answers,
slowly: enough for a short command or a translation, not for long reasoning.
So a field node is worth equipping for the short jobs, and the long ones
belong on an institutional node or on a partner's platform. Below that size
the choice of models with an acceptable licence thins out quickly, which is a
finding worth saying out loud rather than discovering on a dig.

**The keys of external services never live in this file**: they are the node's
secrets, and a node that offers no external service needs none.

## The photogrammetric engine — a separate container, and its licence

A node can reconstruct a model from a cluster of photographs
(`POST /v1/photogrammetry`, which names the room in its body as `room_id`). The engine is **NodeODM**, run as a
container of its own. In the dev stack (`dev-stack/`, which both the field
Mac and the institutional Pi run) it is **on by default since 23 December
2026**: `./fcn-up.sh` pulls and starts it with the rest of the node. It costs
2.8 GB of disk for the image plus a working area bounded by the cleanup
window; a machine without that room switches it off with
`NODEODM_ENABLED=false` in `.env.dev` (the scripts then neither pull nor start
it). In production the Ansible role keeps it off unless `nodeodm_enabled` is
set.

**The licence is AGPL-3.0**, not MIT as this repository said until 22 December
2026, and the difference matters: the AGPL asks that the source be offered to
whoever uses the service over a network, not only to whoever receives the
binary. StratiGraph accepts it, for public nodes too, on the condition that
already describes how it is used here — the engine is a **separate, unmodified
container**, pulled from the published image. No file of this repository goes
into that image and no line of it is changed, so what is distributed is what
its authors published.

The version in use is pinned in `dev-stack/docker-compose.dev.yml`
(`opendronemap/nodeodm:3.6.2` since 23 December 2026; 3.5.6 before). Its source, for that exact
version, is at <https://github.com/OpenDroneMap/NodeODM> under the matching
tag, and the engine it drives at <https://github.com/OpenDroneMap/ODM>. A node
offering reconstruction to other people should say so where it says what it
runs.

One default is worth knowing because it was measured rather than chosen:
`texturing-single-material` is **off**. With it on, the engine writes the glTF
binary, compresses it with Draco, and then packs the texture into a single
material — a stage that rewrites the texturing folder and takes the glb with
it. Two runs on the same twenty photographs, everything else equal: on, the
archive carried a 34 MB OBJ with a 112 MB texture and no glb; off, it carried
`odm_textured_model_geo.glb`. Between a packed texture and a model the
ecosystem can open, the node keeps the model.

What the node asks the engine for is in `app/odm_archive.py` (`OUTPUTS`): the
model, the point cloud, the report, **the bare mesh and the camera poses**. The
last two matter because without them a trace drawn on a photograph cannot be
carried onto the model, and without asking for them explicitly an archive of
photographs with no GPS comes back without the cameras at all.

## On a host — the whole system

*One playbook, one host, everything behind TLS. This half says what you need
before you start, what the single command does, and what to check afterwards.*

The map of the pieces is [`ARCHITECTURE-SYSTEM.md`](ARCHITECTURE-SYSTEM.md);
this is the operational half. The playbook itself lives in the
[`heriverse-ansible`](https://github.com/StratiGraph-ECCCH/heriverse-ansible) repository.

> **The object store is RustFS** (`rustfs/rustfs:1.0.2`, pinned with its
> digest), in this role as on the dev stack. StratiGraph Server and the two
> sibling services talk to it with `boto3` and read only `EM_ASSET_S3_*`.

---

### What comes up

Nine containers behind one Caddy, which terminates TLS and routes by path:

| public route | container | what it serves |
|---|---|---|
| `/` | heriverse | the 3D front end |
| `/server/*` | heriverse-server | Heriverse's own API |
| `/auth/*` | keycloak | identity — one realm for everything |
| `/couchdb/*` | couchdb | documents (Heriverse's scenes, and the Catalog's index) |
| `/em/*` | **StratiGraph Server** | rooms: the live graph, its assets, the WebSocket |
| `/catalog/*` | **StratiGraph Catalog** | the studies as published: search, HDT view, "open in…" |
| `/iiif/*` | cantaloupe | the IIIF Image API, straight out of the bucket |
| ~~`/assets/*`~~ | ~~rustfs~~ | **to be removed** (MICRO-DTC3, 25 Dec 2026): a road to the bucket that passes no gate. Nothing uses it; assets are read through `/em/v1/assets/sha256:<hex>` and the room routes. See «The bucket is private» |

Caddy obtains and renews the certificate itself. That single origin is not
cosmetic: it is what removes mixed-content errors, and it is what makes a token
in a query string defensible for a viewer that cannot set a header.

---

### Prerequisites — the part that is ops, and is yours

1. **A host.** Linux, Docker installed (the role does not install it), enough
   disk for the object store. This is where the studies will live.
2. **A domain pointing at it.** Caddy needs a name it can prove, over ports 80
   and 443. Without a real name there is no public certificate, and everything
   below still works but only over an internal CA nobody trusts.
3. **The images.** `StratiGraph Server` and `StratiGraph Catalog` are built from the `Dockerfile`
   in each repo and pushed to the registry the defaults name
   (`git.3dresearch.it:5050/stratigraph/…`). Change `em_server_image` /
   `em_catalog_image` if they live somewhere else.
4. **The secrets, from outside the repository.** RustFS's keys
   (`rustfs_access_key` / `rustfs_secret_key`) and CouchDB's. There are **no defaults** for them, deliberately: a default
   password is the same password on every deployment. Put them in the inventory,
   in an Ansible Vault file, or in the environment.

> Verified: rendering the compose template **without** the CouchDB credentials
> fails at that task with `'couchdb_user' is undefined`. That is the intended
> behaviour — the alternative is a catalogue that comes up with a password
> somebody could read in a git history.

---

### Two shapes, and the certificate tells them apart

Everything above describes one host with a public name. There are two deployments
in front of us and only one of them looks like that. The difference is not the
services — those are the same — it is how the origin gets a certificate, and that
decides what has to be true about the network.

#### The node says which kind it is — `EM_NODE_KIND`

The setting and its three words are at the top of this page, because they
are the same on every road — your computer, a host, a cluster. On a host it
is an Ansible variable, written into the service's environment by the
playbook; the two shapes below are what an `institutional` node has to be
true about its network.

#### The institutional node — a public name

The templates already assume this shape: `Caddyfile.j2` opens with
`{{ server_name }} {` and carries **no `tls` directive**, so Caddy obtains and
renews the certificate by itself over ports 80 and 443. Nothing is handed to it.

"We already have certificates" is usually the wrong shape of answer, because a
host is one of three things and only the first works as the templates stand:

1. **Caddy is the front door.** Public A record, 80 and 443 reachable from the
   internet. ACME does the rest, including renewal. This is today's default.
2. **The institution terminates TLS** on its own reverse proxy and forwards to
   us. Then Caddy must **not** attempt ACME — it would fail and keep retrying —
   the site block has to be plain `http://`, and the proxy has to forward the
   headers the services read. A small change to the template, but not an
   automatic one.
3. **Certificates handed over as files.** `tls /path/fullchain.pem /path/key.pem`
   — and somebody owns the renewal, which is the half that is forgotten and then
   expires on a Sunday.

Two institutional nodes are **two deployments**, not one with two names: the
realm, the bucket, the studies and the audience are per-instance, and a handoff
link names the host it was asked from — so a study opened from one node points at
that node. That is correct behaviour, and not something to paper over with a
shared name.

#### The Field Computing Node — a local network, no public reachability

The prerequisite above says that without a real name everything still works "but
only over an internal CA nobody trusts". On an FCN that sentence understates the
cost, because of what a browser withholds from a page it does not consider a
secure context: **camera, microphone and geolocation**. The field assistant is
exactly those three. So on a node in a trench, TLS that browsers trust is not
polish — it is the feature.

Three ways, in the order worth trying:

1. **A real subdomain resolved to a private address, with a DNS-01 certificate.**
   `fcn.<domain>` → `192.168.x.x`, and Caddy proves the name by writing a TXT
   record instead of by being reachable. The result is a publicly trusted
   certificate on a network with no inbound path, and **nothing to install on any
   phone**. The cost is real and worth stating: the stock `caddy:2-alpine` image
   has no DNS providers compiled in, so this needs a Caddy built with the
   provider plugin and an API credential for the zone. This is the one to aim
   for.

   **Two things that are easy to get wrong here, because they concern different
   moments.** *Issuing* the certificate needs the node to reach the internet
   outbound — to Let's Encrypt and to the DNS provider's API — for a few seconds;
   it needs no inbound path, no public address and no open port. *Using* it needs
   nothing at all: a certificate is a signed file with a date on it, and a browser
   checks the signature and the clock, never the internet. So the node is issued
   or renewed wherever it has connectivity — at base, on a phone hotspot, the
   evening before leaving — and then works for the rest of its ~90 days on a
   network with no uplink whatsoever. Plan the renewal before a campaign, not
   during one.

   The second is **name resolution in the field**, and it bites at use time
   rather than at issue time. The `A` record is public and points at a private
   address, which is legitimate and common; but a phone on a trench network with
   no uplink cannot ask a public resolver anything. So the field router (or the
   node itself) has to answer for that name locally — a DNS override on the
   access point mapping `fcn.<domain>` to the node's LAN address. Without it the
   certificate is perfect and nobody can reach the name it certifies. Note also
   that some resolvers refuse to return private addresses for public names
   ("DNS rebinding protection"); the local override sidesteps that too.
2. **The internal CA, trusted per device** (`tls internal` — what the dev stack
   does). Free, and it works, but every phone that will record anything has to
   install *and* trust that CA. On iOS those are two separate steps in two
   different settings screens, once per device — to be done before leaving for
   the site, not in a trench with no signal.
3. **Plain HTTP.** Not an option here. It is the configuration in which the
   assistant quietly loses the three permissions it exists for, and says nothing
   about it.

There is no fourth way. A certificate that browsers trust is one signed by a CA
they already carry, and no public CA signs anything without some contact with the
internet at some point. Either the node touches the network occasionally (1), or
the trust is installed by hand on each device (2).

The field assistant is **not in the playbook yet**: `heriverse-ansible` carries
the other nine services and not this one. When it lands its route is `/chat/*`,
under the same rule as everything else on this page — one origin, one
certificate.

---

### The command

```bash
ansible-playbook -i <inventory> playbook/heriverse.yml
```

It creates the service user, clones the Heriverse compose repository, writes the
**rendered** `docker-compose.yml` and `Caddyfile` over the ones in it, brings the
stack up and runs the entrypoint.

Two notes for whoever runs it:

* the repository has `role/` (singular), so the playbook cannot resolve the role
  `heriverse` without help. Point `ANSIBLE_ROLES_PATH` at a directory containing
  it under that name, or add an `ansible.cfg`. *Reported, not changed: it is the
  repository's own arrangement, not a typo of ours.*
* the role uses `community.docker.docker_compose_v2`, so that collection must be
  installed (`ansible-galaxy collection install community.docker`).

#### Variables worth knowing

| variable | default | what it decides |
|---|---|---|
| `server_name` | `heriverse.example.com` | **the** domain. Everything public is derived from it |
| `em_server_enabled` / `em_catalog_enabled` | `true` | whether the StratiGraph services come up at all |
| `rustfs_enabled` | `true` | object store on (RustFS, plus the one-shot `rustfs-init` that makes the bucket). Off ⇒ StratiGraph Server falls back to a directory (single instance only) |
| `iiif_enabled` | `true` | Cantaloupe on. Needs the object store |
| `em_catalog_couchdb_enabled` | `true` | the Catalog's index in CouchDB. Off ⇒ SQLite on a volume |
| `em_server_audience` / `em_catalog_audience` | `StratiGraph Server` | the audience each service requires in a token |
| `rustfs_access_key` / `rustfs_secret_key`, `couchdb_user` / `_password` | **none** | from the inventory or the Vault |
| `rustfs_image`, `rustfs_bucket`, `rustfs_api_port` / `rustfs_console_port` | `rustfs/rustfs:1.0.2`, `em-assets`, `9000` / `9001` | the store, its bucket and its ports |
| `em_asset_s3_console_url` | empty | the RustFS console link the node map offers (`EM_ASSET_S3_CONSOLE_URL`) |
| `EM_CORPUS_CURATORS` (env on StratiGraph Server) | **empty** | the ORCIDs allowed to read the **whole** resident DTC corpus. The register's per-file **slice** (`GET /v1/corpus?sha256=…`) is open to any authenticated caller — that is what clients use — but the lot is the provenance of every study on the instance, so it is a curation read and it is **off until somebody is named**. A refusal is a 403 that says so |
| `EM_CORPUS_OPEN` (env on StratiGraph Server) | unset | `1` opens the whole read to any authenticated caller. For a single-user instance; kept as one visible setting rather than a special case in the code |
| `EM_CORPUS_DIR` (env on StratiGraph Server) | falls back to `EM_SNAPSHOT_DIR` | where the resident corpus lives **when there is no object store**. With the S3 store configured the register rides in the same bucket as the assets it describes (`em/corpus.em.json`) and needs no setting |
| `EM_VOCABULARIES_DIR` (env on StratiGraph Server) | the platform's user folder (`~/.local/share/extendedmatrix/vocabularies` in the container) | the node's **vocabulary folder** — s3Dgraphy's `vocab_dir()`, the same one every EM tool shares on a desktop. What is installed there (by an operator, `POST /v1/vocab/install`, or by copying package folders in) is served as `GET /v1/vocabularies/catalog.json` and `/v1/vocabularies/<id>.emvocab.zip`, tiers A and B only. Point it at a mounted volume, or the vocabularies go with the container |
| `EM_SCORTA_DIR`, `EM_SCORTA_AUTO`, `EM_SCORTA_RESERVE_MB`, `EM_SCORTA_LIST_URL` (env on StratiGraph Server) | `/srv/em-data/scorta`; on by itself for `EM_NODE_KIND=field` and `institutional`; 2048 MB (and at least a tenth of the disk); EMStudio's `docs/scorta.json` on GitHub | the node's **store** of StratiGraph's public resources (training paths, vocabularies A/B): where it lives, whether the node fills it by itself, what stays free for the field's photographs and models, where the one list is refreshed from. See `docs/SCORTA.md` |

The URL topology is **already correct** in the templates: StratiGraph Server writes
`https://<server_name>/iiif/3` into its manifests and dials
`http://cantaloupe:8182/iiif/3` to measure images; StratiGraph Catalog writes
`https://<server_name>` into its "open in…" answers and reaches RustFS and CouchDB
by service name. Nothing about it has to be assembled by hand — see
[`URL-TOPOLOGY.md`](URL-TOPOLOGY.md) for why the two forms are two variables.

---

### Checking it without deploying

Everything below was **executed** while writing this page, against the templates
as they stand. None of it needs a host.

Render the compose template with example values and let Docker judge it:

```bash
ansible-playbook render.yml -e tpl_src=role/templates/docker-compose.yml.j2 -e tpl_dest=/tmp/dc.yml
docker-compose -f /tmp/dc.yml config
```

Measured (18 October 2026): **VALID**, twelve services — `caddy cantaloupe
couchdb heriverse heriverse-server keycloak postgres rustfs rustfs-init
stratigraph-catalog stratigraph-chatbot stratigraph-server` — and the volumes
`chatbot_data couchdb_config couchdb_data em_catalog_data em_data
em_documents_data keycloak_data rustfs_data`.

With the Catalog on its SQLite index and no object store
(`em_catalog_couchdb_enabled: false`, `rustfs_enabled: false`,
`iiif_enabled: false`): **VALID**, nine services, StratiGraph Server on
`EM_ASSET_DIR`, and the StratiGraph Catalog block
carries `EM_CATALOG_DB` instead of `COUCHDB_URL`. The config gating works in
both directions, which is the point of testing the *off* case at all.

Let Caddy judge its own file:

```bash
docker run --rm -v "$PWD:/work:ro" caddy:2-alpine caddy validate --config /work/Caddyfile --adapter caddyfile
```

Measured: **Valid configuration**, with all four StratiGraph routes present —
`/em/*`, `/catalog/*`, `/iiif/*`, `/assets/*`.

And the playbook itself:

```bash
ansible-galaxy collection install community.docker
ANSIBLE_ROLES_PATH=<dir containing role as "heriverse"> ansible-playbook --syntax-check playbook/heriverse.yml
```

Measured: **green**.

---

### After a deploy

```bash
curl -s https://<server_name>/em/v1/health | jq
curl -s https://<server_name>/catalog/health | jq
```

What to look for, in both answers:

* `"auth": "keycloak"` — **not** `dev-no-auth`. If it says the latter, the
  service did not get its OIDC environment and is answering to anybody;
* StratiGraph Server: `"asset_store": "s3 (…)"` — if it says `memory`, uploads are
  living in a process and will vanish with it;
* StratiGraph Catalog: `"container_store": "s3 (…)"` and `"index": "couchdb (…)"`.

Then the one that proves the architecture rather than the wiring:

```bash
curl -s -X POST https://<server_name>/catalog/reindex -H "Authorization: Bearer $TOKEN" | jq
```

It rebuilds the catalogue's index from the containers in the bucket. If it
answers with the number of studies you expect, the index is a projection and the
bucket is the truth — which is the property that makes the backup policy simple:
**back up the bucket** (and CouchDB, for Heriverse's own documents). The Catalog
index is derivable; the studies are not.

---

### Changing the realm after the first deploy

**Editing the realm JSON does not change a realm that already exists.** Keycloak's
`--import-realm` imports only when the realm is *absent*; on every later boot it
finds the realm and skips the file. So a change written into the repository,
committed and deployed, can sit there looking done and never be in effect —
and nothing says so. The symptom arrives later and elsewhere: a redirect URI
that is "clearly configured" and still refused, a mapper that is in git and not
in the token.

Measured on the dev stack, 2026-08-31, while adding the field assistant's client
configuration: the change had to be applied **twice** to be both real and
durable —

* **to the running realm**, through Keycloak's admin API, which is what takes
  effect now;
* **into the JSON**, which is what a *new* deployment (or a `--wipe`) will get.

Neither half is optional. The JSON alone is a plan; the admin API alone is a
change that the next fresh node will not inherit. Whoever edits a realm on a
live host should say, in the same breath, that they did both — and a realm
change that cannot be verified in a token is not verified at all: decode one and
look.

---

### Keycloak's admin credentials — the setting that fails in silence

A node that signs people in with ORCID also has to be able to **create** them in
Keycloak: the first time somebody arrives with their iD, the node makes their
account. For that it needs an administrator of its own, and it reads it from
four variables:

| variable | what it is |
|---|---|
| `EM_KC_ADMIN_URL` | where Keycloak is, as the server reaches it (`http://keycloak:8080` inside the compose network, not the public name) |
| `EM_KC_REALM` | the realm the people live in (`em-dev` on the dev stack) |
| `EM_KC_ADMIN_CLIENT_ID` + `EM_KC_ADMIN_CLIENT_SECRET` | a confidential client with a service account — **the production shape** |
| `EM_KC_ADMIN_USER` + `EM_KC_ADMIN_PASSWORD` | an admin of the `master` realm through `admin-cli` — the dev stack's shape |

Either pair will do; the service account is the one to use on an institutional
node, because it is scoped to the realm and it is not a person's password.

**The trap, measured on 26 November 2026.** Keycloak's own admin variables
(`KEYCLOAK_ADMIN` / `KEYCLOAK_ADMIN_PASSWORD`, which belong to the Keycloak
container) and the server's (`EM_KC_ADMIN_*`) are two different settings.
Changing the password in Keycloak without changing it in the server's
environment leaves a node that looks perfectly well: it starts, it answers, the
console says the administrator is *configured* — and it creates nobody. The
first ORCID sign-in then fails with `user_not_found`, which sends whoever is
looking into the realm's import, the redirect URIs and the identity provider:
everywhere except the place where the fault is. A day was lost there.

Two things follow, and the second is the one to remember:

* **A `restart` is not enough.** A container keeps the environment it was
  created with, so changing a variable and restarting changes nothing. Recreate
  it (`docker compose up -d --force-recreate stratigraph-server`, or the
  playbook, or a rollout in the cluster).
* **Ask the node, do not assume.** `GET /v1/admin/node-kind` — the console's
  *Node health* panel — now **tries** the credentials instead of checking that
  they exist. If Keycloak refuses them the answer is a `bad` check,
  `kc-admin-refused`, which names the status it got back and says to recreate
  the container. «Configured» and «answering» are two questions, and only the
  second one is worth asking.

### The bucket is private, and the permissions in the database

**The bucket answers only to keys** (25 December 2026). No anonymous reading,
no anonymous listing, no public policy: every byte reaches a person through
the node's gate — the room route, or `GET /em/v1/assets/sha256:<hex>`, the
node's own address of a file, which asks every room that holds it. The node
checks at start what a stranger could do (an anonymous GET of an object, an
anonymous listing); a bucket that lets either through is an ERROR in the log
and `bucket_privacy` in `GET /v1/admin/storage`, and with
`EM_REQUIRE_PRIVATE_BUCKET=1` the node does not start.

**No proxy road to the store.** The development stack used to route
`/assets/*` straight to RustFS — closed only by the bucket's default. Nobody
used it, and it is gone from `dev-stack/Caddyfile.dev`; the template of
`heriverse-ansible` still has one, to be removed there.

**Cantaloupe is a second reader.** The IIIF image server reads the pictures out
of the bucket by digest, with credentials of its own (its `S3Source`
configuration), and **read-only credentials are enough**: it never writes.
Whether a person may see a picture is not Cantaloupe's decision — the proxy
asks the node first (`forward_auth` → `/v1/iiif-authz`). The node is the only
door of the decision; Cantaloupe is a reader of the bytes, with a key that can
do nothing else.

**The permissions live beside the documents.** With the documents' database
configured, the per-room access lists and the homes of the files are tables
(`room_acl`, `asset_home`), and the digest index writes its photograph in
`digest_rights` (what the graph says about each file, with the room's
revision; the embargo's verdict is decided at the moment of each request and
never stored). At the first start the server copies the files it finds into the
empty tables, reading each record back; any difference and it stays on the
files and says why in `/v1/health`. The files are left where they are.
`EM_PERMISSIONS_STORE=files` is the way back; `python -m app.permissions_store
back` first copies into the files what changed since the move.

### What this page does not cover

* **OpenShift.** The node alone, as an image in an institution's cluster, is
  [`deploy/openshift/`](../deploy/openshift/README.md) — manifests, the
  variables classified, and the page for the cluster's administrators.
* **Turning the host on** — provisioning the machine, the DNS record, the
  firewall. That is ops, and it is deliberately outside the playbook.
* **The production Catalog's own features** — PID/DOI minting, FAIR publication,
  the browse UI. Those are 3DR's, on the WP6 infrastructure; what deploys here is
  our reference implementation of the contract.
* **Backups and monitoring.** Named, not solved: the bucket is the study data,
  `em_data` is the room documents, CouchDB holds documents for two systems.

## Environment variables, in one place

Every variable StratiGraph Server reads, with the default the code falls back
to when it is absent, grouped by what it is about. Where this page already
explains one, the row points there. The variables of the sibling services
(StratiField, the Catalog, Keycloak, NodeODM itself) are not here: they belong
to those services.

One habit is worth keeping: **set a variable only when you mean to change it.**
For many of these an empty value is not the same as an absent one — the default
applies only when the variable is missing, and an empty number stops the server
at start-up. This is why the cluster's ConfigMap lists only the keys a
deployment has to fill.

### The node itself

| variable | default | what it decides |
|---|---|---|
| `EM_NODE_KIND` | unset (`node`) | the kind of node — see *The one setting that is the same everywhere* at the top |
| `EM_NODE_PROFILE` | unset | the older spelling of `personal`; still read for the kind and for the personal file store |
| `EM_NODE_NAME` | empty (then the host and port of `EM_PUBLIC_BASE`) | the name this node signs with and shows to other nodes and on its pages |
| `EM_PUBLIC_BASE` | empty | the node's public address, from which handoff links and recording addresses are built; empty means the node has no public name and says so |
| `EM_SERVER_PUBLIC_URL` | empty | the older spelling of `EM_PUBLIC_BASE`, read only when that one is empty |
| `EM_SERVER_HOST` / `EM_SERVER_PORT` | `127.0.0.1` / `8000` | where the server listens when started directly with `python -m app.main`; a container's own command decides otherwise |
| `EM_CORS_ORIGINS` | `*` | the browser origins allowed to call the API, comma-separated |
| `EM_NODE_KEY_FILE` | `node-key.pem` beside the people register | the file of the node's signing key, used for people packages and transfers between nodes |
| `EM_PERSONAL_ROOT` | unset | on a personal node, the folder whose files the rooms cite by reference instead of copying |

### Sign-in

| variable | default | what it decides |
|---|---|---|
| `OIDC_ISSUER` | empty | the realm whose tokens the server accepts; with neither issuer nor audience the server runs as `dev-no-auth` (see *After a deploy*), and with only one of the two it refuses to start |
| `TOKEN_ENDPOINT` | empty | Heriverse's spelling: when `OIDC_ISSUER` is empty, the issuer is derived from this token address |
| `OIDC_JWKS_URI` | the issuer plus `/protocol/openid-connect/certs` | where the server fetches the realm's signing keys — the internal address (see [`URL-TOPOLOGY.md`](URL-TOPOLOGY.md)) |
| `OIDC_AUDIENCE` | empty (then `CLIENT_ID_em`, then `CLIENT_ID_emserver`) | the audience a token must carry |
| `OIDC_REQUIRED_SCOPE` | empty | a scope every token must also carry |
| `EM_SERVER_ALLOW_ANON` | off | `1` declares that running without sign-in is intended; it changes only what the log says, and is ignored once the realm is configured |
| `EM_CONSOLE_CLIENT_ID` | `em-console` | the public client the console and the web pages sign in with |
| `EM_CONSOLE_REDIRECT_URI` | empty | the return address the pages announce for sign-in |
| `EM_CONSOLE_SCOPE` | `openid profile email` | the scopes the pages ask for |
| `EM_NATIVE_CLIENT_ID` | empty | the public client a desktop application (EM Tools in Blender) signs in with; empty means the realm has none |
| `EM_ORCID_IDP_ALIAS` | `orcid` | the name of the realm's ORCID identity provider |
| `EM_ORCID_IDP_PROBE` | on | `0` stops the server from checking, for `/v1/auth-config`, whether that provider has a client |
| `EM_KC_ADMIN_URL`, `EM_KC_REALM`, `EM_KC_ADMIN_CLIENT_ID` / `_SECRET`, `EM_KC_ADMIN_USER` / `_PASSWORD` | empty | the node's own Keycloak administrator — see *Keycloak's admin credentials* |

### People and roles

| variable | default | what it decides |
|---|---|---|
| `EM_OPERATORS` | empty (nobody) | the ORCIDs that are operators of this node, comma-separated |
| `EM_OPERATOR_ROLE` | `em-operator` | the realm role that also makes an operator |
| `EM_CREATOR_ROLE` | `em-creator` | the realm role that makes a creator, who may open rooms |
| `EM_CREATE_POLICY` | `editors` | who may create rooms and groups: `editors` (creators only) or `anyone` |
| `EM_ALLOW_TEST_PEOPLE` | off | lets the test people in; an institutional node refuses them anyway. Whether the node is «in trial» is no longer a variable: it is the number of trial users in its register (`docs/NODE-ADMIN-API.md`, «Trial users») |
| `EM_NODE_TRIAL` | — | **retired on 1 Jan 2027, does nothing.** If it is still set, the preflight and the console say to remove it. A node that had it on is, from that version, a plain node of its kind |
| `EM_ACCREDITED_FILE` | unset | the list of accredited people, applied to profiles and teams at every start |
| `EM_CORPUS_CURATORS`, `EM_CORPUS_OPEN` | empty / unset | who reads the whole DTC corpus — see *Variables worth knowing* |

### Where the node keeps its state

| variable | default | what it decides |
|---|---|---|
| `EM_SNAPSHOT_DIR` | unset (memory) | the folder of the room documents, and the fallback for every register below; without it, and without the database, everything dies with the process |
| `EM_DOCUMENTS_DSN` | empty | the documents' Postgres database as one connection string; when set it is preferred to the folder |
| `EM_DOCUMENTS_HOST`, `EM_DOCUMENTS_PORT`, `EM_DOCUMENTS_DB`, `EM_DOCUMENTS_USER`, `EM_DOCUMENTS_PASSWORD` | empty, port `5432` | the same database, piece by piece; a half-filled set refuses to start |
| `EM_ROOM_DIR` | `EM_SNAPSHOT_DIR` | the register of rooms |
| `EM_PERMISSIONS_STORE` | `postgres` when the documents' database is set, else `files` | where the per-room access lists and the homes of the files live: the tables `room_acl` and `asset_home`, filled from the files at the first start, or the files of before. `files` is the way back — see *The bucket is private, and the permissions in the database* |
| `EM_ACL_DIR` | `EM_SNAPSHOT_DIR` | who may do what in each room (with `EM_PERMISSIONS_STORE=files`), and the groups |
| `EM_PEOPLE_DIR`, `EM_INVITE_DIR`, `EM_NUMBERS_DIR`, `EM_PROPOSALS_DIR`, `EM_PROJECTIONS_DIR`, `EM_USAGE_DIR` | `EM_ACL_DIR`, then `EM_SNAPSHOT_DIR` | people, invitations, reserved numbers, proposals, the index of projections, the count of model calls |
| `EM_UPLOAD_DIR` | `uploads-in-progress` under `EM_SNAPSHOT_DIR`, else the system's temporary folder | where resumable uploads wait until they are complete |
| `EM_ASSET_HOMES_DIR` | `asset-homes` under `EM_SNAPSHOT_DIR` | which room is the home of each file (with `EM_PERMISSIONS_STORE=files`) |
| `EM_BACKUP_BUCKET` | the asset bucket | the bucket of the Blender safety copies, when the node has an object store |
| `EM_BACKUP_DIR` | `blend-backups` under `EM_SNAPSHOT_DIR` | the folder of those copies, when it has none |
| `EM_BACKUP_REGISTER_DIR` | `blend-backup-register` under `EM_SNAPSHOT_DIR` | the register of those copies |
| `EM_CORPUS_DIR`, `EM_VOCABULARIES_DIR` | see *Variables worth knowing* | the resident corpus without an object store; the vocabulary folder |
| `EM_PHRASEBOOK_DIR` | unset | the folder of this node's own `phrases.csv` for the field tools |

### Files

| variable | default | what it decides |
|---|---|---|
| `EM_ASSET_S3_ENDPOINT`, `EM_ASSET_S3_ACCESS_KEY`, `EM_ASSET_S3_SECRET_KEY`, `EM_ASSET_S3_BUCKET` | empty | the object store (RustFS or any S3-compatible store): all four or none, and a half-filled set refuses to start |
| `EM_ASSET_S3_SECURE` | from the endpoint (`http://` means off) | whether the store is spoken to over TLS |
| `EM_REQUIRE_PRIVATE_BUCKET` | unset (`1` in the OpenShift deploy) | `1`: the node refuses to start on a bucket a stranger can read or list, or one it cannot measure. Unset: it starts and says so in the log and in `/v1/admin/storage` |
| `EM_ASSET_DIR` | unset (memory) | a folder for the files when there is no object store; right for one instance only |
| `EM_ASSET_DISK` | unset | with an object store: a path on the same disk as the bucket's data, so that the node can say how much room is left for files when another node knocks (the estimate before a first descent). Unset, the room is said «not known», with the reason |
| `EM_ASSET_S3_CONSOLE_URL` | empty | see *Variables worth knowing* |
| `EM_ASSET_LIST_CAP` | `50000` | how many stored files the operators' list of files reads before it says it stopped |

### Rooms

| variable | default | what it decides |
|---|---|---|
| `OPS_BATCH_MAX` | `1000` | the most operations one `POST /v1/rooms/{id}/ops` may carry; above it the answer is 413 |
| `EM_OPLOG_KEEP` | `10000` | how many operations a room's lasting log keeps |
| `EM_OPLOG_SLACK` | `1000` | how far the log may grow past that before it is pruned |
| `EM_SAVE_AFTER_OPS` | `64` | after how many operations a room is written to disk |
| `EM_SAVE_AFTER_QUIET_SECONDS` | `2.0` | …or after how many seconds of quiet |
| `EM_PRESENCE_BEAT_SECONDS` | `10` | how often a silent client says it is still there |
| `EM_PRESENCE_QUIET_AFTER_SECONDS` | `30` | after how much silence a person shows as quiet |
| `EM_TRASH_DAYS` | `30` | the days a room or a file stays in the trash — see *Cleaning up rooms* |
| `EM_TRASH_SWEEP` | on | `0` switches off the automatic emptying (a round every six hours, the first five minutes after start) |
| `EM_BULK_ROOMS` / `EM_BULK_BYTES` | `20` / 5 GiB | the threshold of *operations in bulk* — see *Cleaning up rooms* |
| `EM_SYNC_AUTO_LOOP` | on | `0` removes the automatic delivery to peers altogether; with it on, the round still waits for an operator (`PUT /v1/admin/sync/auto`) |
| `EM_SYNC_PARTIAL_DAYS` | 7 (institutional) · 2 (field, personal) | days a half-arrived synchronised file is kept after its last byte; the default follows `EM_NODE_KIND`, a written value wins |
| `EM_SYNC_PARTIAL_SWEEP` | on | `0` switches off the background round that drops old half-arrived files (the first five minutes after start, then every hour); the sync doors still clean. The same round drops the orphaned temp files of a streamed upload (`put-*.part`, left by a process killed mid-upload) one day after their last byte — a window of their own, not moved by `EM_SYNC_PARTIAL_DAYS`, because nothing can resume them; one this process is writing is never touched. Half files the field TAKES (the pull, `via: pull`) are the same `sync-*.part` and follow the same rule |

### The node's neighbours, and its health page

| variable | default | what it decides |
|---|---|---|
| `EM_IIIF_PUBLIC` / `EM_IIIF_INTERNAL` | empty / the public one | the image server, as written into manifests and as dialled — see [`URL-TOPOLOGY.md`](URL-TOPOLOGY.md), which also lists the older spellings |
| `EM_CATALOG_INTERNAL` / `EM_CATALOG_PUBLIC` | empty | the catalogue, as probed and as offered to a browser |
| `EM_STRATIFIELD_INTERNAL` / `EM_FIELD_ASSISTANT_URL` | empty | StratiField, the same two ways (`EM_CHATBOT_INTERNAL` is still read as the older name) |
| `EM_EMSTUDIO_INTERNAL` / `EM_EMSTUDIO_WEB_URL` | empty | EMStudio in the browser, the same two ways |
| `EM_KEYCLOAK_CONSOLE_URL`, `EM_NODEODM_CONSOLE_URL` | empty | the browser links the *Node health* panel offers for those services |
| `EM_TOOLS_EMSTUDIO_DOWNLOAD`, `EM_TOOLS_EMSTUDIO_MANUAL` | `https://extendedmatrix.org/download`, `https://docs.extendedmatrix.org` | where `/v1/node` sends people to install EMStudio and read its manual — a node with no route out can point at a local mirror |
| `EM_TOOLS_BLENDER_DOWNLOAD`, `EM_TOOLS_BLENDER_MANUAL` | `https://blender.extendedmatrix.org`, the EM Tools installation page | the same for EM Tools in Blender |
| `EM_HEALTH_DEADLINE` | `2.5` s | how long the health page waits for one service |
| `EM_HEALTH_TIMEOUT` | `2.0` s | the connection timeout inside that wait |
| `EM_HEALTH_COUNT_CAP` | `5000` | how many objects the storage check counts before it says «at least» |

### Photogrammetry and projection

| variable | default | what it decides |
|---|---|---|
| `NODEODM_URL` | empty | where the engine is; empty means this node has none, and `POST /v1/photogrammetry` answers 503 |
| `NODEODM_TOKEN` | empty | the engine's token, if it asks for one |
| `NODEODM_ENABLED` | unset | `false` shows the engine as switched off by choice rather than unreachable — see *The photogrammetric engine* |
| `NODEODM_START_HINT` | empty | the sentence the health page shows to say how to switch the engine on |
| `EM_ODM_MAX_CONCURRENCY` | `2` | the processes the engine is asked to use for one reconstruction; `0` leaves it to the engine |
| `EM_PHOTOGRAMMETRY_DEADLINE` | `14400` s (four hours) | how long one reconstruction may run |
| `EM_PHOTOGRAMMETRY_HISTORY` | `50` | how many finished jobs (reconstructions and projections) the node remembers |
| `EM_PROJECTION_DEADLINE` | `1800` s | how long one projection of traces onto a model may run |
| `EM_PROJECTION_MASK_MAX_SIDE` | `1600` | the long side of a mask redrawn from the model; `0` redraws at full resolution |

### Models

| variable | default | what it decides |
|---|---|---|
| `EM_MODELS_FILE` | unset (no models) | the list of models this node offers — see *A model on the node* |
| `EM_MODEL_TIMEOUT` | `60` s | how long the node waits for a model's answer |
| `EM_EXTERNAL_DAILY_MAX` | `0` (no limit) | how many calls to external services the node makes in a day; they are counted either way |
| `EM_MODEL_KEY_<PROVIDER>` | empty | the key of an external provider, one variable per provider; a node's secret, never in the list
