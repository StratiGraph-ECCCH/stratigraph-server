# StratiGraph Server on OpenShift

The node as an image inside an institution's OpenShift. Measured on 18 November
2026; every number below comes from a run, and says which.

```
deploy/openshift/
  base/                     the node alone: Deployment (+ preflight), Service,
                            Route, ConfigMap, Secret (empty), PVC
  components/
    postgres-nostro/        «we bring it»: PostgreSQL 16 for the documents
    s3-nostro/              «we bring it»: RustFS 1.0.2 as the object store
    keycloak-nostro/        «we bring it»: Keycloak 24 in dev mode — trials only
  overlays/
    casa/                   «you tell us»: everything external is the house's
    portatile/              «we bring it»: everything ours (OpenShift Local)
  ASKING-THE-HOUSE.md       one page for the platform's administrators
```

```
oc apply -k deploy/openshift/overlays/casa        # the institutional node
oc apply -k deploy/openshift/overlays/portatile   # a node with nobody's services
```

## The boundary

Every external dependency is a **value with two forms**: *we bring it* (a
component that runs the service and writes its address into the ConfigMap) or
*you tell us* (an address, a secret, a bucket, filled in by hand). The base
assumes neither. Mix freely: `casa` + `components/postgres-nostro` is a node
whose house gives identity and storage but no database.

| dependency | «you tell us» | «we bring it» |
|---|---|---|
| identity (OIDC) | `OIDC_ISSUER`, `OIDC_AUDIENCE`, `OIDC_JWKS_URI` | `components/keycloak-nostro` (dev mode: **trials only**) |
| object store (S3) | `EM_ASSET_S3_ENDPOINT`, `EM_ASSET_S3_BUCKET` + the key pair in the Secret | `components/s3-nostro` |
| documents' database | `EM_DOCUMENTS_HOST`, `EM_DOCUMENTS_DB` + user/password in the Secret | `components/postgres-nostro` — or **none**: revisions then live on the volume |
| public address | the Route `host` + `EM_PUBLIC_BASE` | the router's generated name |

**Stay logged in on this computer** (1 Jan 2027). The realm's sign-in page has
a box, empty by default; ticked, the session lasts 14 days, browser closed or
not. `components/keycloak-nostro` mounts the optional ConfigMap
`stratigraph-kc-providers`, which carries the small compiled Java authenticator
that makes the box travel through ORCID. It is a file and nothing more: no
preview feature of Keycloak is switched on (the first version, in JavaScript,
needed `--features=scripts`; it is gone):

    oc create configmap stratigraph-kc-providers \
      --from-file=em-remember.jar=dev-stack/keycloak/providers/em-remember.jar

then, once, from the server pod: `python -m app.stay_logged_in --apply`.
Without the ConfigMap Keycloak starts all the same and the box works on the
password page only. With the house's Keycloak (`overlays/casa`) the same two
steps are the house's to take: `dev-stack/keycloak/README.md`, «Resta
collegato», has the commands and the clicks.

Not in these manifests: the node's neighbours (catalogue, field assistant,
IIIF, photogrammetry engine). They are separate images, the server only *points*
at them (`EM_CATALOG_INTERNAL`, …, all optional), and a node without them is a
whole node that says «not configured» on its page.

## Where it writes — measured

With S3 and Postgres configured, a run as `--user 54321:0` with a **read-only
root filesystem** that created a room, stored a file, archived a `.blend`, made
a group, an invitation, a person, a people package and began an upload, left
files **only** under `EM_SNAPSHOT_DIR`:

```
node-key.pem  people.json  groups.json  <room>.room.json  <room>.acl.json
<room>.invites.json  node-log.jsonl  asset-homes/  blend-backup-register/
uploads-in-progress/
```

and nothing in `/tmp` or `$HOME`. (`<room>.acl.json` comes from the k3s run
below, with real tokens: in dev mode a room gets no owner, so no ACL file.)
`node-key.pem` is the node's **signing key**:
lose the volume and every node that trusts this one stops recognising it. Hence
one PVC on `/srv/em-data`, `ReadWriteOnce`, one replica, `Recreate`. Installed
vocabularies go to `EM_VOCABULARIES_DIR`, set to the same volume (its default
is under `$HOME`, i.e. the container's own disk).

The Dockerfile's header still says «Stateless by construction: no volume» and
«scale it by adding replicas». Measured, neither holds today.

## The bucket is private

A requirement, not a default (MICRO-DTC3, 25 December 2026). The asset bucket
answers **only to keys**: no anonymous `GetObject`, no anonymous listing, no
public-read policy, no website hosting. The keys that may read it are two:

* the node's own (`EM_ASSET_S3_ACCESS_KEY` / `_SECRET_KEY`): read, write,
  delete, create the bucket if it is missing;
* **Cantaloupe's**, when a IIIF image server is beside the node: it reads the
  pictures from the bucket by digest with credentials of its own
  (`CANTALOUPE_SOURCE_STATIC: S3Source`, the `S3SOURCE_*` keys of its
  configuration), and **read-only is enough** — `s3:GetObject` on the bucket's
  objects, nothing else. The decision who may see a picture is not Cantaloupe's:
  the proxy asks the node first (`forward_auth` → `/v1/iiif-authz`), so the
  server stays the only door of the *decision*, while Cantaloupe is a second
  reader of the *bytes*. Ask the house for a second, read-only key for it.

The node does not write a bucket policy (it would be a vendor-specific act on
somebody else's store); it **checks**. At start it tries what a stranger
would: an anonymous GET of an object and an anonymous listing. A bucket that
answers either is logged as an ERROR and shown by `GET /v1/admin/storage`
(`bucket_privacy`); with `EM_REQUIRE_PRIVATE_BUCKET=1` — set in
`base/configmap.yaml` — **the pod does not start**, and a bucket the probe cannot
measure counts as not private: in doubt, refuse. No proxy route may lead to the
store either: the node's own address of an asset is
`GET /em/v1/assets/sha256:<hex>`, through the gate.

## Permissions in Postgres

With `EM_DOCUMENTS_*` set, the per-room ACLs and the homes of the assets live in
the documents' database (`room_acl`, `asset_home`), and the photograph of the
digest index in `digest_rights` (MICRO-DTC3). At the first start the server
copies the files it finds beside the snapshots (`<room>.acl.json`,
`asset-homes/`) into the empty tables, in one transaction, reading each record
back and comparing it; any difference, or a file that will not read, and it
writes nothing and stays on the files, saying why in `/v1/health`. The files
are left where they are.

The way back is a variable: `EM_PERMISSIONS_STORE=files`, and restart. Whatever
changed after the move lives in Postgres only, so copy it out first:

```
python -m app.permissions_store back            # Postgres → the files, verified
python -m app.permissions_store verify          # the two side by side, reads only
python -m app.permissions_store migrate --dry-run
```

## The probes — measured

| endpoint | when it answers | how long | what it can say |
|---|---|---|---|
| `/health` | as soon as uvicorn listens | ~2 ms | in-process: versions, stores, counts |
| `/v1/node` | from the same moment | **~6 s** with unreachable neighbours | probes catalogue / IIIF / field assistant; **always 200** |

So neither answers «only when ready»: the server has no running state that is
not ready. Stores are built before the port opens (~0.5 s with nothing to knock
on, ~4 s with an unreachable realm), and a store that does not answer makes the
**process exit** — S3 after ~21 s, Postgres after ~37 s — which the kubelet sees
as a crash, not as a failed probe. `/v1/node` as a probe would restart this pod
because *another* service is down. All three probes ask `/health`; the
`startupProbe` gives 60 s.

## The preflight

Without configuration the server starts — by design, on a laptop — in
`dev-no-auth` (every `/v1` route open) and with `memory` stores (measured:
`docker run --user 54321:0` on the bare image, `/health` 200, `auth:
dev-no-auth`). Behind a public Route that is the worst outcome, and the server
cannot tell a laptop from a Route. The deployment can, so the Deployment runs
`python -m app.preflight` as an init container with the same environment: a
missing obligatory value leaves the pod in `Init:Error`, and

```
oc logs deploy/stratigraph-server -c preflight
```

names each one. `tests/test_preflight.py` removes the obligatory variables one at
a time and requires a refusal naming each, and checks that **every** variable
the code reads is classified in the tables below.

## The variables — enumerated from the code, not from a compose

Every name read in `app/` (122, counted 25 Dec 2026) plus the two the s3Dgraphy library reads for
the node. Aliases are on the same row. «Empty» and «absent» are the same for
all of them **except** where the default column says *absent only*: there an
empty value replaces the default with `""`, so leave those out of the ConfigMap.

Not in these tables, because no code reads it: `EM_STRATIFIELD_EXTRA_NETWORK`
(29 Dec 2026) is a setting of the dev stack's `fcn-up.sh`, which attaches the
`stratifield` container to one more Docker network
(`dev-stack/docker-compose.extra-network.yml`) — on the class-C node, ARC's
`stratigraph-diario_default`, so StratiField reaches the diary backend that
listens only on the host's `127.0.0.1:5011` as
`http://stratigraph-diario-backend-1:5000`. On OpenShift there is nothing to
declare: pods reach each other by Service name, and StratiField's
`EM_STRATIFIELD_ARC_OFFLINE_URL` points at ARC's Service directly.

### Obligatory

The preflight refuses to start without these.

| variable | read at | why the node cannot stand without it |
|---|---|---|
| `EM_NODE_KIND` | `app/node_kind.py:55` (older: `EM_NODE_PROFILE`) | the kind decides the safe defaults; `institutional` refuses test people |
| `EM_PUBLIC_BASE` | `app/handoff.py:220` (older: `EM_SERVER_PUBLIC_URL`) | every link and every package for another node is built from it; must be `https://…/em` |
| `OIDC_ISSUER` | `app/auth.py:115` (or `TOKEN_ENDPOINT`, `:116`) | without it, `dev-no-auth`: every route open |
| `OIDC_AUDIENCE` | `app/auth.py:137` (or `CLIENT_ID_em`, `CLIENT_ID_emserver`) | idem; half of the pair is refused by the server itself |
| `EM_SNAPSHOT_DIR` | `app/store.py:449`, and the default of every directory below | rooms, ACL, people, the node's key: memory without it. The preflight also *writes* there |
| `EM_ASSET_S3_ENDPOINT` | `app/assets.py:543` | the files. Without S3: `EM_ASSET_DIR`, or memory |
| `EM_ASSET_S3_BUCKET` | `app/assets.py:546` | created by the server if the key may (`app/assets.py:394`) |
| `EM_ASSET_S3_ACCESS_KEY` | `app/assets.py:544` | **secret** |
| `EM_ASSET_S3_SECRET_KEY` | `app/assets.py:545` | **secret** |

The four `EM_ASSET_S3_*` may be replaced, together, by `EM_ASSET_DIR` on the
volume (one replica, no object store). Half of them is refused.

### Obligatory when another is set

| variable | read at | when |
|---|---|---|
| `EM_DOCUMENTS_DB` | `app/documents.py:155` | `EM_DOCUMENTS_HOST` set |
| `EM_DOCUMENTS_USER` | `app/documents.py:156` | idem — **secret** |
| `EM_DOCUMENTS_PASSWORD` | `app/documents.py:158` | idem — **secret** |

### Secret

Everything in the Secret, and nothing else: `EM_ASSET_S3_ACCESS_KEY`,
`EM_ASSET_S3_SECRET_KEY`, `EM_DOCUMENTS_USER`, `EM_DOCUMENTS_PASSWORD`,
`EM_DOCUMENTS_DSN` (it carries the password), `EM_KC_ADMIN_CLIENT_ID`,
`EM_KC_ADMIN_CLIENT_SECRET`, `EM_KC_ADMIN_USER`, `EM_KC_ADMIN_PASSWORD`,
`NODEODM_TOKEN`, `EM_ARC_TOKEN` (the voice engine's token, for the node class
test; `EM_STRATIFIELD_ARC_TOKEN` is its fallback when the server sees it).

### Optional, with a declared default

**Storage**

| variable | read at | default |
|---|---|---|
| `EM_REQUIRE_PRIVATE_BUCKET` | `app/assets.py` | `1` in `base/configmap.yaml`: the pod refuses to start on a bucket a stranger can read or list (see «The bucket is private»). Absent: the node starts and says it in the log and in `/v1/admin/storage` |
| `EM_VOCABULARIES_DIR` | s3dgraphy `authorities/packages.py:99` | `$XDG_DATA_HOME` or `$HOME/.local/share` + `/extendedmatrix/vocabularies` — the container's disk: **set it** |
| `XDG_DATA_HOME` | s3dgraphy `authorities/packages.py:110` | `$HOME/.local/share` |
| `EM_ASSET_S3_SECURE` | `app/assets.py:547` | from the endpoint: `http://` → plain, else TLS |
| `EM_ASSET_DIR` | `app/assets.py:730` | none → memory (only without S3) |
| `EM_ASSET_DISK` | `app/assets.py` (`room_left`) | none: with S3 the room left for files is «not known» in the knock's answer. A path visible to the server on the SAME disk as the bucket's data (a field node whose object store and server share one SSD) — then it is measured there and said to the peer that knocks |
| `EM_DOCUMENTS_HOST` | `app/documents.py:151` | none → revisions as files in `EM_SNAPSHOT_DIR` |
| `EM_DOCUMENTS_PORT` | `app/documents.py:162` | `5432` |
| `EM_DOCUMENTS_DSN` | `app/documents.py:148` | none (instead of the five pieces) |
| `EM_ROOM_DIR` | `app/store.py:413` | `EM_SNAPSHOT_DIR` |
| `EM_PERMISSIONS_STORE` | `app/permissions_store.py` | `postgres` when `EM_DOCUMENTS_*` is set (ACLs in `room_acl`, asset homes in `asset_home`, moved in from the files at the first start), else `files`. `files` is the way back — see «Permissions in Postgres» |
| `EM_ACL_DIR` | `app/access.py` | `EM_SNAPSHOT_DIR` (only with `EM_PERMISSIONS_STORE=files`) |
| `EM_INVITE_DIR` | `app/invites.py:240` | `EM_ACL_DIR`, then `EM_SNAPSHOT_DIR` |
| `EM_PEOPLE_DIR` | `app/people.py:195` | `EM_ACL_DIR`, then `EM_SNAPSHOT_DIR` |
| `EM_NUMBERS_DIR` | `app/numbers.py:258` | `EM_ACL_DIR`, then `EM_SNAPSHOT_DIR` |
| `EM_NODE_KEY_FILE` | `app/transfer.py:67` | `<people dir>/node-key.pem` |
| `EM_CORPUS_DIR` | `app/corpus.py:219` | `EM_SNAPSHOT_DIR` (only without S3) |
| `EM_ASSET_HOMES_DIR` | `app/asset_homes.py` | `EM_SNAPSHOT_DIR/asset-homes` (only with `EM_PERMISSIONS_STORE=files`) |
| `EM_STAMP_INDEX_DIR` | `app/stamp_index.py:522` | Postgres when `EM_DOCUMENTS_*` is set; otherwise `EM_SNAPSHOT_DIR/stamps` |
| `EM_SIGNED_ADDRESS_MIN_BYTES` | `app/my_files.py:80` | `33554432` (32 MiB) — below it, `POST …/objects/{sha}/address` gives the node's own address instead of one signed by the store |
| `EM_UPLOAD_DIR` | `app/uploads.py:59` | `EM_SNAPSHOT_DIR/uploads-in-progress`, else `/tmp/em-uploads` |
| `EM_BACKUP_BUCKET` | `app/blend_backups.py:334` | the asset bucket |
| `EM_BACKUP_DIR` | `app/blend_backups.py:338` | `EM_SNAPSHOT_DIR/blend-backups` (only without S3) |
| `EM_BACKUP_REGISTER_DIR` | `app/blend_backups.py:352` | `EM_SNAPSHOT_DIR/blend-backup-register` |
| `EM_ACCREDITED_FILE` | `app/accredited.py:44` | none (no list applied at start) |
| `EM_MODELS_FILE` | `app/models_catalog.py:53` | none (the node offers no model, and says so) |
| `EM_PHRASEBOOK_DIR` | `app/phrasebook.py:37` | none (the node keeps no phrases of its own; the common phrasebook travels in the image) |
| `EM_USAGE_DIR` | `app/switchboard.py:149` | `EM_ACL_DIR`, then `EM_SNAPSHOT_DIR` |
| `EM_PROPOSALS_DIR` | `app/proposals.py:105` | `EM_ACL_DIR`, then `EM_SNAPSHOT_DIR` |
| `EM_MODEL_TIMEOUT` | `app/switchboard.py:443` | `60` seconds |
| `EM_EXTERNAL_DAILY_MAX` | `app/switchboard.py:352` | `0` — off. The ceiling on calls to a third party's service, per day and per model: counted always, limited only where there is real spending |
| `EM_MODEL_KEY_<PROVIDER>` | `app/switchboard.py:228` | none — **a secret**: the node's key for that provider, built from the entry's `provider:` in upper case (`EM_MODEL_KEY_OLLAMA`). Written here by hand because the name is composed at call time and no scan can see it |
| `EM_PERSONAL_ROOT` | `app/assets.py:719` | none — personal nodes only |
| `EM_SCORTA_DIR` | `app/scorta.py:117` | `/srv/em-data/scorta` when the volume is writable, else `$HOME/.stratigraph/scorta` — the node's store (`docs/SCORTA.md`) |
| `EM_SCORTA_LIST_URL` | `app/scorta.py:188` | EMStudio's `docs/scorta.json` on GitHub (*absent only*: empty = the list is never refreshed, the image's copy rules) |
| `EM_SCORTA_SEED` | `app/scorta.py:314` | `1` — on the first start the paths (and, on a node that fills by itself, the vocabularies) of the day of the build are laid out from the image; `0` = no |
| `EM_SCORTA_AUTO` | `app/scorta.py:629` | from the kind: `field` and `institutional` fill the store by themselves, any other kind only when the manager asks; `1`/`0` override |

**Identity and people**

| variable | read at | default |
|---|---|---|
| `OIDC_JWKS_URI` | `app/auth.py:131` | `<issuer>/protocol/openid-connect/certs` — but set it: `app/node_health.py:324` reads only this variable and, without it, the operator page says «every /v1 route is open» on a node that enforces tokens (measured) |
| `OIDC_REQUIRED_SCOPE` | `app/auth.py:138` | none |
| `EM_SERVER_ALLOW_ANON` | `app/auth.py:139` | off — **never set it here**; ignored when OIDC is configured |
| `EM_OPERATORS` | `app/operators.py:64` | none: only the realm role grants operators |
| `EM_OPERATOR_ROLE` | `app/operators.py:58` | `em-operator` |
| `EM_CREATOR_ROLE` | `app/people.py:72` | `em-creator` |
| `EM_CREATE_POLICY` | `app/people.py:78` | `editors` |
| `EM_ALLOW_TEST_PEOPLE` | `app/people.py:84` | off (refused anyway on `institutional`) |
| `EM_CORPUS_CURATORS` | `app/corpus.py:332` | none |
| `EM_CORPUS_OPEN` | `app/corpus.py:339` | off |
| `EM_KC_ADMIN_URL` | `app/keycloak_admin.py:58` | none: the node does not manage Keycloak accounts |
| `EM_KC_REALM` | `app/keycloak_admin.py:59` | none |
| `EM_ORCID_IDP_ALIAS` | `app/identity.py:132`, `app/keycloak_admin.py:64` | `orcid` (*absent only* in `identity.py`) |
| `EM_ORCID_IDP_PROBE` | `app/main.py:694` | on |
| `EM_CONSOLE_CLIENT_ID` | `app/main.py:654` | `em-console` (*absent only*) |
| `EM_CONSOLE_REDIRECT_URI` | `app/main.py:660` | none |
| `EM_CONSOLE_SCOPE` | `app/main.py:667` | `openid profile email` (*absent only*) |
| `EM_NATIVE_CLIENT_ID` | `app/main.py:673` | none |
| `EM_NODE_NAME` | `app/identity.py:119` | the authority of `EM_PUBLIC_BASE` |
| `EM_NODE_TRIAL` | `app/trial.py` | **retired on 1 Jan 2027: does nothing.** It opens no door and declares nothing; if it is still set (any value but empty, `0`, `false`, `no`, `off`) the preflight says `EM_NODE_TRIAL IS SET AND DOES NOTHING` and the console's checks carry `trial-var-retired` — remove it. A trial is declared by marking the people who test as **trial users** (People, `POST /v1/admin/people/{orcid}/trial`): the node counts them in its register and says so (the console in red, the preflight line `TRIAL USERS: n active`, `trial` on `GET /v1/node`, `/v1/auth-config` and `host_info`); on an institutional node the password door opens for them only. A node that had this variable on — even the real institutional node — is now a plain node of its kind |
| `EM_FIELD_SIGNIN_CLIENT_ID` | `app/field_entry.py` | none: no sign-in by name. On a field node (`EM_NODE_KIND=field`), the Keycloak client the node asks a token from when a person signs in with their NAME instead of their iD (`POST /v1/field-sign-in`); it needs direct access grants and the `em-server` audience. The dev compose passes `DEV_CLIENT_ID` (`em-server`, already so in the realm) |
| `EM_FIELD_SIGNIN_CLIENT_SECRET` | `app/field_entry.py` | none (a public client). The secret of that client; the dev compose passes `DEV_CLIENT_SECRET`, which `fcn-field-setup.sh` generates per field node. Read from the environment only, never logged |
| `EM_CORS_ORIGINS` | `app/main.py:369` | `*` |

**Neighbours and faces** (absent = «not configured» on the node's page)

| variable | read at | default |
|---|---|---|
| `EM_IIIF_PUBLIC` | `app/main.py:2876` (older: `EM_IIIF_BASE`) | none |
| `EM_IIIF_INTERNAL` | `app/main.py:2877` (older: `EM_IIIF_INTERNAL_BASE`) | `EM_IIIF_PUBLIC` |
| `EM_IIIF_PUBLIC_BASE` | `app/node_health.py:363` | none (console link only) |
| `EM_CATALOG_INTERNAL` | `app/node_health.py:589` | none |
| `EM_CATALOG_PUBLIC` | `app/node_health.py:389` (or `EM_CATALOG_PUBLIC_URL`) | none |
| `EM_STRATIFIELD_INTERNAL` | `app/node_health.py:593` | none |
| `EM_CHATBOT_INTERNAL` | `app/ambiente.py` — the older name of `EM_STRATIFIELD_INTERNAL`, still read | none |
| `EM_FIELD_ASSISTANT_URL` | `app/handoff.py:139` | none |
| `EM_EMSTUDIO_WEB_URL` | `app/handoff.py:122` | none |
| `EM_EMSTUDIO_INTERNAL` | `app/node_health.py:751` | none |
| `EM_KEYCLOAK_CONSOLE_URL` | `app/node_health.py:330` | none |
| `EM_ASSET_S3_CONSOLE_URL` | `app/node_health.py:285` | none |
| `EM_NODEODM_CONSOLE_URL` | `app/node_health.py:532` | none |
| `NODEODM_URL` | `app/node_health.py:734`, `app/photogrammetry.py:44` | none |
| `NODEODM_ENABLED` | `app/node_health.py:735` | unsaid |
| `NODEODM_START_HINT` | `app/node_health.py:736` | none |
| `EM_TOOLS_EMSTUDIO_DOWNLOAD` | `app/main.py:836` | `https://extendedmatrix.org/download` (*absent only*) |
| `EM_TOOLS_EMSTUDIO_MANUAL` | `app/main.py:838` | `https://docs.extendedmatrix.org` (*absent only*) |
| `EM_TOOLS_BLENDER_DOWNLOAD` | `app/main.py:839` | `https://blender.extendedmatrix.org` (*absent only*) |
| `EM_TOOLS_BLENDER_MANUAL` | `app/main.py:841` | the EM-tools installation page (*absent only*) |

**Tuning.** *Absent only* for the ones marked: there an empty value is not
a default but a crash — measured, `EM_TRASH_DAYS=''`, `EM_HEALTH_DEADLINE=''`
and `EM_OPLOG_KEEP=''` each make `import app.main` exit 1 (`int("")`); the
photogrammetry ones are the same `int()`/`float()` but were NOT measured to
fail (`import app.main` exits 0 with them empty). `EM_SAVE_AFTER_*` and
`EM_PRESENCE_*` log and keep the default.

| variable | read at | default |
|---|---|---|
| `EM_TRASH_DAYS` | `app/trash.py:27` | `30` (*absent only*) |
| `EM_BULK_ROOMS` | `app/trash.py:29` | `20` (*absent only*) |
| `EM_BULK_BYTES` | `app/trash.py:30` | 5 GiB (*absent only*) |
| `EM_TRASH_SWEEP` | `app/main.py:156` | `1` (on) |
| `EM_SYNC_AUTO_LOOP` | `app/main.py:185` | `1` (the driver's automatic round runs, and does nothing until an operator switches it on with `PUT /v1/admin/sync/auto`; `0` = no round at all) |
| `EM_SYNC_SILENCE` | `app/peers.py` | `120` seconds without a byte, and a delivery in pieces gives the line up for dropped — on both sides: the sender stops the piece, the receiver stops waiting and keeps what arrived (the silence of the line, not the length of the transfer) |
| `EM_SYNC_PARTIAL_DAYS` | `app/uploads.py` | by the kind of node (`EM_NODE_KIND`): `7` days on an institutional or undeclared node, `2` on a field or personal one — how long after its last byte a half-arrived synchronised file (`sync-<hex>.part` beside the upload sessions) is kept. Written, it wins over the kind. The receiver drops older ones itself: at its sync-bytes doors, and in a background round |
| `EM_SYNC_PARTIAL_SWEEP` | `app/main.py` (`_sync_partial_sweeper`) | `1` (on): the background round that drops the old half-arrived files without anybody knocking — the first 5 minutes after start, then every hour; `0` = only the doors clean. The same round drops orphaned streamed-upload temp files (`put-*.part`) one day after their last byte (a window of their own), never one being written |
| `EM_TWINNING_URL` | `app/main.py` (`POST /v1/admin/twinning/ticket`) | empty: the ticket must say `url` — the address a field node answers at, written into its tickets |
| `EM_TWINNING_CA_FILE` | `app/main.py` (`POST /v1/admin/twinning/ticket`) | empty: no root certificate in the ticket unless the request gives `ca` (a PEM file: this node's own authority, for a field that must verify it) |
| `EM_SCORTA_LOOP` | `app/main.py:191` | `1` (the store's background round runs; `0` = not even the seed from the image — the tests' setting) |
| `EM_ROOM_SWEEP` | `app/room_sweep.py` | `1` (at start-up a background round reads every room's document as the gate does and opens the faults of the rooms that do not read; `0` = no round, the tests' setting) |
| `EM_ROOM_SWEEP_PAUSE` / `EM_ROOM_SWEEP_MAX_MB` / `EM_ROOM_SWEEP_DELAY` | `app/room_sweep.py` | `0.2` s between two rooms / `64` MB, a larger document is left to the gate / `2` s before starting |
| `EM_PROBLEMS` | `app/problems.py` | `1` (the register of problems: 5xx, WARNING/ERROR lines, room faults, failed syncs, starts and stops — in Postgres `node_problems`, else a file, else memory; `0` = off, the tests' setting) |
| `EM_PROBLEMS_KEEP_DAYS` / `EM_PROBLEMS_MAX` / `EM_PROBLEMS_QUEUE` / `EM_PROBLEMS_PEOPLE_DAYS` | `app/problems.py` | `90` days after an entry's last time / `5000` entries / `5000` queued events, beyond which they are dropped and counted / `30` days before a person's internal id is forgotten |
| `EM_PROBLEMS_DIR` | `app/problems.py` | where the file goes when there is no Postgres (default `<EM_SNAPSHOT_DIR>/problems`) |
| `EM_REVISION_PROTECT_DAYS` | `app/pinned.py` | `90` (days an automatic revision of a room protects the files it cites from the trash; pinned versions protect theirs always) |
| `EM_PINS_DIR` | `app/pinned.py` | where pinned versions go when there is no Postgres (`room_pins` with it; default `<EM_SNAPSHOT_DIR>/pins`) |
| `EM_STORE_CHECK` / `EM_STORE_CHECK_MBPS` / `EM_STORE_CHECK_DAYS` / `EM_STORE_CHECK_EVERY` / `EM_STORE_CHECK_START` | `app/store_check.py` | `1` (the slow round that reads the store's bytes again; `0` = off) / `8` MB a second / each file at most every `30` days / a round every `60` minutes / the first `600` seconds after start-up |
| `EM_NODE_CLASS_PROBE` / `EM_NODE_CLASS_PROBE_DELAY` / `EM_NODE_CLASS_PROBE_RETRY` / `EM_NODE_CLASS_PROBE_TIMEOUT` | `app/node_class.py` | `1` (the short voice test of the node class runs in the background; `0` = off, the tests' setting) / the first `60` seconds after start-up / again every `1800` s while the engine does not answer / `30` s per file before it «does not finish» |
| `EM_VOICE_ARCHIVE_DIR` / `EM_VOICE_ARCHIVE_BUCKET` / `EM_VOICE_ARCHIVE_MAX_BYTES` | `app/voice_archive.py` | where the kept voice recordings live: unset = the node's bucket under the prefix `voice-archive/` (or that other bucket), else a folder, else beside the snapshots / the node's bucket / `209715200` (200 MB) per recording |
| `EM_VOICE_ARCHIVE_PURGE` / `EM_VOICE_ARCHIVE_PURGE_DELAY` / `EM_VOICE_ARCHIVE_PURGE_EVERY` | `app/voice_archive.py` | `1` (the purge of expired voice recordings runs in the background, reading the date on each object; `0` = off, the tests' setting) / the first `60` seconds after start-up / again every `21600` s (six hours) |
| `EM_AI_FEEDBACK_MAX` | `app/ai_feedback.py` | `200000`: how many feedbacks on the AI tools the node holds at most; beyond, `POST /v1/ai-feedback` answers `507` until somebody exports and clears |
| `EM_ARC_STREAM_URL` / `EM_STRATIFIELD_ARC_STREAM_URL` | `app/node_class.py` | none — ARC's streaming engine (`ws://…/ws`) the voice test talks to; StratiField's variable is the fallback. Unset = no test, and the class rests on the requirements |
| `EM_NODE_CLASS_SAMPLES` / `EM_NODE_CLASS_LANGUAGE` | `app/node_class.py` | none — a folder of 16 kHz mono 16-bit WAV files, the first four by name / `it` |
| `EM_NODE_CLASS_MODELS_DIR` | `app/node_class.py` | none — the diary models' folder, mounted read-only, so the page can say whether the ~3.5 GB are there; unset = «I do not know» |
| `EM_STORE_CHECK_DIR` | `app/store_check.py` | where the dates of the store check go without Postgres (`asset_verified` with it; default `<EM_SNAPSHOT_DIR>/store-check`) |
| `EM_PROBLEMS_CLIENTS` | `app/problems.py` | `1` — `POST /v1/problems/report`, the tools' error reports (only from signed-in people, only with a dated consent; MICRO-DTC9); `0` switches it off (404) |
| `EM_PROBLEMS_CLIENT_DAYS` | `app/problems.py` | `30` days from the last time before a tool's report goes (said in `/v1/health` → `tool_errors.keep_days`) |
| `EM_PROBLEMS_CLIENT_MAX_BYTES` / `EM_PROBLEMS_CLIENT_RATE` / `EM_PROBLEMS_CLIENT_NODE_RATE` / `EM_PROBLEMS_CLIENT_WINDOW` | `app/problems.py` | `65536` bytes per report (413 above) / `30` reports per person / `600` for the whole node / in a window of `600` s (429 with `Retry-After`) |
| `EM_LOG_LEVEL` | `app/problems.py` | `INFO` — the lowest level of the node's own lines on the container's output (each with an ISO time and its level) |
| `EM_SCORTA_RESERVE_MB` | `app/scorta.py:237` | `2048` MB stay free for the field's photographs and models, and never less than a tenth of the disk; empty or wrong keeps the default |
| `EM_SCORTA_PROBE_S` | `app/scorta.py:665` | `300` s between two looks at the network; empty or wrong keeps the default |
| `EM_SCORTA_FRESH_H` | `app/scorta.py:666` | `6` h institutional, `24` h field: a copy older than this is refreshed; empty or wrong keeps the default |
| `EM_PHOTOGRAMMETRY_HISTORY` | `app/photogrammetry.py:48` | `50` (*absent only*) |
| `EM_PROJECTION_MASK_MAX_SIDE` | `app/projection.py:81` | `1600` px (the long side of the masks the model draws; `0` = the photograph's own size) |
| `EM_PROJECTION_DEADLINE` | `app/projection.py:72` | `1800` s (a projection is seconds with Embree and minutes without) |
| `EM_PROJECTIONS_DIR` | `app/projection.py:444` | falls back to `EM_ACL_DIR`, then `EM_SNAPSHOT_DIR`; unset = memory, and the proposals die with the process |
| `EM_ODM_MAX_CONCURRENCY` | `app/nodeodm_client.py:417` | `2` (quanti processi il motore usa in parallelo: dipende dalla macchina, non dal progetto) |
| `EM_PHOTOGRAMMETRY_DEADLINE` | `app/photogrammetry.py:60` | `14400` s (*absent only*) |
| `EM_HEALTH_DEADLINE` | `app/node_health.py:50` | `2.5` s (*absent only*) |
| `EM_HEALTH_TIMEOUT` | `app/node_health.py:54` | `2.0` s (*absent only*) |
| `EM_HEALTH_COUNT_CAP` | `app/node_health.py:61` | `5000` (*absent only*) |
| `EM_OPLOG_KEEP` | `app/oplog.py:147` | `10000` (*absent only*) |
| `EM_OPLOG_SLACK` | `app/oplog.py:153` | `1000` (*absent only*) |
| `EM_SAVE_AFTER_OPS` | `app/keeping.py:106` | `64` |
| `EM_SAVE_AFTER_QUIET_SECONDS` | `app/keeping.py:107` | `2.0` |
| `EM_PRESENCE_BEAT_SECONDS` | `app/presence.py:115` | `10` |
| `EM_PRESENCE_QUIET_AFTER_SECONDS` | `app/presence.py:120` | `30` |
| `OPS_BATCH_MAX` | `app/main.py:4467` | `1000` |
| `EM_ASSET_LIST_CAP` | `app/main.py:6190` | `50000` |

**Not read by the image**

| variable | read at | note |
|---|---|---|
| `EM_SERVER_HOST`, `EM_SERVER_PORT` | `app/main.py:7506` | only by `python -m app.main`; the image's `CMD` is uvicorn on `0.0.0.0:8000` |

## Gates, as run on 18 November 2026

- `kubectl apply -k … --dry-run=client` **and** `--dry-run=server` (k3s 1.31
  with the `route.openshift.io/v1` CRD from `openshift/api`) on `base`,
  `overlays/casa`, `overlays/portatile`: no error. Not run against a real
  OpenShift API server: none was available.
- `docker run --user 54321:0` on the built image: starts, `/health` 200; with
  the full configuration also with `--read-only`.
- `overlays/portatile` **applied** on the same k3s, with the pods patched as
  restricted-v2 would (`runAsUser: 1000650000`, `runAsGroup: 0`, `fsGroup`):
  all four pods Running, 0 restarts; preflight «complete»; `auth: keycloak`,
  Postgres and S3 stores; 401 without a token, room created and file stored
  with a real token from the bundled Keycloak; the room survived a restart.
- `overlays/casa` applied as committed (empty): without the Secret the kubelet
  stops the pod (`secret … not found`); with an empty Secret the pod stays in
  `Init:Error` and the preflight names `EM_PUBLIC_BASE`, the OIDC pair and the
  asset store.
- `tests/test_preflight.py`: each obligatory variable removed → refusal naming
  it; every variable the code reads is classified above.
