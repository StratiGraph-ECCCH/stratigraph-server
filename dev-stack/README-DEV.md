# The dev stack — RustFS + Keycloak + StratiGraph Server on a laptop

*macOS (Colima or Docker Desktop) · Linux (native) · Windows (WSL 2)*

**What this is.** A local stack for *our* development, not a second deployment
path. The real server — and a local FCN and an institutional node are the same
service, only differently addressed — is provisioned with the production
Ansible/compose (`heriverse-ansible`). What runs here is the **same StratiGraph Server
image**, the **same wire**, and the **same S3 implementation of the
AssetStore**, on RustFS. The only thing
this directory adds is the two things StratiGraph Server
depends on, next to it, so the promotion arc can be exercised against a **real
object store** without a remote host.

**What it is not.** Not a place for production secrets, and not a different code
path. `.env.dev.example` holds dev-only S3 keys (`em-dev-s3`) and a realm called
`em-dev`: every value in it would be a vulnerability on anything reachable.

---

## Two roads — from the code, or from the published images

*Decided by E.D. on 1 November 2026. Both roads stay alive.*

Told once, in the manual: [`docs/DEPLOYMENT.md`, *From the code, or from the
published images*](../docs/DEPLOYMENT.md#from-the-code-or-from-the-published-images)
— what each road builds or downloads, who chooses (`--images` / `--source`,
`EM_NODE_ROAD`, the node kind), where the tags live, and the test that holds the
images road to its promise.

**On a development machine the road is `--source`** (E.D., 1 December 2026),
and the reason is worth a sentence because it is easy to pick the other one by
accident while chasing a version. The three services are not published at the
same pace: the server comes out almost daily, StratiField and the Catalogue are
released rarely. Measured on 1 December, the published tags were
`stratigraph-server:1.6.0-dev.113` beside `stratigraph-stratifield:1.6.0-dev.3`
and `stratigraph-catalog:1.6.0-dev.3`. So switching a development stack to the
images road to get a newer SERVER drags the field assistant and the catalogue
back by weeks — their code and the s3Dgraphy inside them. From the code, every
service is what the checkout says, which is what a development machine is for.

The images road stays what it was built for: a node somebody else installs,
where nothing is compiled and the tags say exactly what is running.

---

## Prerequisites — WHAT IS ACTUALLY NEEDED, PER PLATFORM

**Two things on the host: Docker, and a shell.** Everything else is inside the
containers, and that is not a slogan — it is the reason this stack can be
brought up on a laptop somebody else administers.

**No package manager is required and none is installed by these scripts.** Not
brew, not chocolatey: they ask for administrator rights on an institutional
laptop, and that is the point where an IT department says no.

The one thing all three platforms share:

```bash
docker info      # if this answers, everything below will work
```

That is the question `fcn-up.sh` asks (`platform.sh`, `sg_docker_ready`). It
used to run `colima status` unconditionally — which is macOS-only — and that is
what made this directory a Mac-only directory.

### macOS

```bash
brew install colima docker docker-compose     # …or install Docker Desktop
colima start --cpu 4 --memory 8 --disk 30
docker context use colima
```

**Colima** is the alternative to Docker Desktop: a small Linux VM exposing a
Docker socket. `docker` is only the client — without one of the two there is no
daemon for it to talk to. `fcn-up.sh` starts Colima **only if `docker info` does
not answer**, so a Mac already running Docker Desktop is left alone.

The `docker context` line is the part people miss: it is what makes `docker` and
`docker compose` speak to the VM instead of looking for a socket that is not
there. Check it any time with `docker context ls` — the active one has a `*`.

### Linux

Docker runs natively; **there is no VM and colima is not involved.**

```bash
sudo apt install docker.io docker-compose-plugin   # Debian/Ubuntu
sudo systemctl enable --now docker
sudo usermod -aG docker "$USER"                    # then re-open the session
docker info
```

One extra package is worth having before you trust the CA:
`sudo apt install libnss3-tools`. Without it `certutil` is missing and
`./fcn-trust-ca.sh` can convince `curl` but not the browser — see below.

### Windows

The scripts are bash: they run in **WSL 2** or in **Git Bash**. WSL 2 is the one
to use — Git Bash has no Docker daemon of its own and would need Docker Desktop
anyway.

```powershell
wsl --install                       # once, from an Administrator PowerShell
```

Then install **Docker Desktop** and turn on *Settings → Resources → WSL
integration* for that distribution. Inside WSL:

```bash
docker info
cd /mnt/c/Users/<you>/…/stratigraph-server/dev-stack
./fcn-up.sh
```

> **Line endings are handled — but only if your clone is recent.** On Windows
> `core.autocrlf` defaults to `true`, so git converts LF to CRLF at checkout, and
> a bash script with CRLF dies in WSL or Git Bash with `$'\r': command not
> found`, pointing at a line that reads perfectly. The repository now carries a
> `.gitattributes` that forces LF (`* text=auto eol=lf`), so a fresh clone is
> already right. A clone made **before** it was added keeps whatever it got:
>
> ```bash
> git rm --cached -r . && git reset --hard      # re-checkout with the new rules
> file dev-stack/fcn-up.sh                      # want: "ASCII text", not "with CRLF"
> ```

**A field node in WSL is the Linux field node** (29 December 2026, after the
class-C node on a Windows desktop). `fcn-get.sh` and `fcn-install.sh --field`
take the Linux branch, with three exceptions stated where they apply:
no avahi (Windows publishes `<pc>.local` over mDNS); at the end of
`./fcn-up.sh` the `.local` name not resolving *from inside WSL* is said to be
normal, with the `curl -k` to run from another machine to check it, and
`verifica-gli-indirizzi.sh` asks the node through 127.0.0.1 under its own name
(`curl --resolve`) instead of reporting it silent; and the CA
reminder names the Windows store and the PowerShell command. `fcn-autostart.sh
on` installs the same systemd unit when the distribution runs systemd
(`[boot] systemd=true` in `/etc/wsl.conf`), and says it does not otherwise; WSL
starts when somebody signs in to Windows, not at power-on.

> **Keep the checkout inside the WSL filesystem if you can** (`~/…` rather than
> `/mnt/c/…`). The compose builds from the checkout, and a bind mount across the
> Windows/Linux boundary is slow enough to be mistaken for a broken build.

---

## WHAT DOES NOT WORK YET, said plainly

**The CA and the browser, on Linux.** `./fcn-trust-ca.sh` now does both stores —
the system one (`update-ca-certificates`, which is what `curl` reads) and
Chrome's own NSS store in `~/.pki/nssdb`. **Firefox has a third**, per profile,
and the script prints the instructions instead of guessing which profile is
open: writing into the wrong one is how an hour is lost.

**The CA and the browser, on Windows — this is the trap.** The script runs
inside WSL or Git Bash, and the browser that has to trust the CA is
**Windows'**. They are two different certificate stores, and nothing done from
the Linux side touches the Windows one. So the script does not pretend: it
copies the `.crt` where Windows can see it (the Windows user profile) and
prints the exact command, with the real path when Windows told it, which has to
be given in an **Administrator** PowerShell:

```powershell
Import-Certificate -FilePath "$env:USERPROFILE\caddy-em-root.crt" -CertStoreLocation Cert:\LocalMachine\Root
```

(PowerShell does not expand `%USERPROFILE%`; that form is for `certutil -addstore
-f Root "%USERPROFILE%\caddy-em-root.crt"` in a Command Prompt. Until 29
December 2026 the script printed the `%…%` form for PowerShell too, broken over
two lines with a `\`, which PowerShell does not read as a continuation.)

After that, **close the browser completely** and reopen it (Chrome and Edge read
the Windows store at startup). And note the consequence, because it is the hour
people lose: `curl` **inside WSL** still refuses, because it reads the Linux
store — run the Linux branch inside WSL too if you need both.

**`em.localhost` — and this one is measured, per resolver.** Everything in this
README sits behind `https://em.localhost:8443`, and that address appears
everywhere as a fact and nowhere as a question. `*.localhost` is **not** resolved
the same way on every machine. Measured 9 October 2026:

| what does the resolving | `em.localhost` |
|---|---|
| macOS (`mDNSResponder`) — `ping`, `curl`, browser | ✅ `127.0.0.1` |
| **glibc with `hosts: files dns`** — the factory default in the official `debian:bookworm-slim` **and** `ubuntu:24.04` images | ❌ **does not resolve** |
| glibc with `nss-myhostname` in the `hosts:` line (most desktop installs) | ✅ `127.0.0.1` |
| musl (Alpine) | ✅ `127.0.0.1` |

So on macOS there is nothing to do: a name never seen before still answers, and
that is not a cache — `mai-visto-prima-42.localhost` resolves and
`mai-visto-prima-42.invalid` does not.

On **Linux it depends on the NSS stack**, and the failing case is a real and
common one: a minimal Debian/Ubuntu install whose `hosts:` line is still `files
dns` — no `systemd-resolved`, no `nss-myhostname`. There the stack comes up
perfectly and the page is not there, which is the most confusing way for this to
fail: every container is healthy and every address is dead.

**The repair is one line in `/etc/hosts`, and it fixes both resolvers at once:**

```bash
echo "127.0.0.1 em.localhost" | sudo tee -a /etc/hosts
```

Check it before blaming the stack — and check it with the command-line client,
not the browser:

```bash
getent hosts em.localhost      # Linux: silence means it does not resolve
```

**Browser and `curl` are two different resolvers, and this is the part not
measured.** Chromium and Firefox apply the RFC 6761 rule for the `localhost`
name themselves, so a browser can well show the page on a machine where `curl`
cannot reach it — and the smoke tests use `curl`. On **Windows** that split is
the expected case (the DNS client does not synthesise `*.localhost`, the browser
does), but it is **not measured here**: there is no Windows machine in this
session, and the same is true of WSL, whose resolution is that of its own
distribution and therefore that of the `hosts:` line in *its* `nsswitch.conf`.
The `/etc/hosts` line above covers both without needing to know the answer,
which is why it is the recommendation rather than a rule in the code.

**Two ports cannot answer on a node, and now they say why.** Measured on the Pi
with the stack up:

```
/em/v1/health  200     /catalog/ui/  200
/em/rooms/     200     /chat/        200
/em/admin/     200     /em/studio/   502     /em/read/  502
```

Those two 502s are **correct**: `Caddyfile.dev` sends them to
`host.docker.internal:5173`, EMStudio's Vite dev server, which runs on the
*host* out of a *fourth* repository — and the Pi has no EMStudio checkout. A
node that never runs it is not broken, and the 502 page says exactly that.

**Since 20 October 2026 `fcn-up.sh` starts that dev server itself.**
`fcn-install.sh` treats EMStudio as the fourth sibling (declared in
`x-sibling-repos`, since it has no `context:` to deduce it from): it clones it,
runs `npm install` in `EMStudio/frontend`, and `npm run build:reader` — the
catalog mounts that `dist`, and without it `/study/{id}/narrative` answers 501.
It never installs npm: if npm is missing it says so and the rest goes on.
`fcn-up.sh` then runs `npm run dev` in the background when the checkout and its
`node_modules` are there, silently skips it when they are not (a field node),
and never starts a second one if `:5173` already answers. Pid and log are
`dev-stack/emstudio-dev.{pid,log}`; `fcn-down.sh` stops it before the
containers. `--no-studio` leaves it off, `--studio` insists and stops before
any pull if it cannot. The dev server stays on the host on purpose:
`vite.config.ts` is written for Caddy (`allowedHosts`), and a file watcher
inside a Colima bind mount would lose hot reload for nothing.

Underneath there was a second cause that a Mac never shows:

```
docker exec em-dev-caddy getent hosts host.docker.internal → does not resolve
grep extra_hosts / host-gateway docker-compose.dev.yml     → nothing
```

**Docker Desktop and Colima provide that name; native Docker Engine does not.**
So on the Pi those routes would have stayed 502 *even with Vite running* — the
route could not resolve its upstream. The compose now declares it
(`extra_hosts: host.docker.internal:host-gateway`, harmless where the name
already exists, and here it resolves to 192.168.5.2), so the 502 means what it
says again.

**A primary host name is learned by Caddy AND by the realm — as of 8 September.**
`./fcn-up.sh fcn.local` used to get a certificate for that name, serve the page
to another machine over trusted TLS, and then kill the login with

```
We are sorry…   Invalid parameter: redirect_uri
```

because the `em-console` client's 28 redirect URIs are hard-wired to
`em.localhost:8443` and `localhost`. `render_realm.py` now **mirrors** the
canonical authority's URIs for the given name — the *paths* stay the ones
already declared and reviewed, only the host changes — and refuses a wildcard in
the host part, which would be an open redirect rather than a development
shortcut. The rendered realm is gitignored; the committed one stays the truth,
and `${REALM_FILE}` defaults to it so `./fcn-up.sh` with no argument behaves
exactly as before.

**The name printed for the other computer is now probed before it is printed.**
Measured: avahi is running and publishing on the Pi, and from a Mac on the same
LAN `ping fcn.local` says `cannot resolve`. The cause is not the Pi — it is an
access point that does not forward multicast between clients, which is the norm
on consumer APs. So the line said an address that does not work as if it did.
Now `fcn-up.sh` tries it and says which of two things it found; and the limit of
the probe is stated too, because from here you can only measure that *this*
machine resolves the name. When it does not hold, the useful line is the
fallback: this machine's IP and the `/etc/hosts` line **for the other machine** —
the name is taught, not bypassed, because the internal CA does not sign for a
bare IP.

**Nothing else is platform-specific.** `fcn-up.sh` and `fcn-down.sh` were the
other two Mac-only spots (`scutil --get LocalHostName`, `colima stop`) and both
now ask `platform.sh`. What is **not** verified is a full run on Linux or on
Windows: `tests/test_un_nodo_che_si_accende_altrove.py` executes the scripts
with a faked `uname` and asserts which commands they call — **61 assertions** —
including that colima is *not* called where it does not exist, that the right
compose is chosen on a machine that has only one of the two, and that the
installer stops before any network when a sibling repository is missing.

**And on 7 September 2026 the stack came up on Linux/arm64 for the first time**,
so the «nobody has brought it up» line is gone for that platform and stays for
Windows:

```
paul@fcn        Debian GNU/Linux 12 (bookworm)   arm64 / aarch64
                Raspberry Pi 5 Model B Rev 1.0   7.9 GiB RAM
                microSD 29 G, 19 G free          (no SSD)
docker 29.8.0   compose v5.5.1 (THE PLUGIN)      buildx 0.37.0
→ seven healthy containers, five of seven ports at 200
```

`sg_compose` found the plugin and did not die on line one — the first real run
of the preferred branch, which does not exist on the Mac this was written on.
And the `aarch64` wheels exist for everything: nothing compiled from source.
**Windows is still unproven.**

> **`docker compose` or `docker-compose`? The scripts no longer care.** Recent
> Docker ships compose as a *plugin* (`docker compose`, two words); a Homebrew
> `docker` sometimes does not, and then only the standalone binary exists
> (`docker-compose`, hyphen). Both take the same arguments.
>
> `fcn-up.sh` and `fcn-down.sh` used to have the hyphenated one **written into
> them**, and on a machine that has only the plugin the very first line answered
> `command not found`. They now ask `sg_compose` (`platform.sh`), which prefers
> the plugin and falls back to the standalone — and if there is neither, says so
> and names the package instead of going on in the dark.
>
> The probe asks the **subcommand** to introduce itself (`docker compose
> version`) and does not look at the `docker` binary, because measured on this
> Mac, 9 October 2026:
>
> ```
> docker compose version  → docker: unknown command: docker compose
> docker-compose version  → Docker Compose version 5.3.0
> ```
>
> `docker` is there and the subcommand is not. The hand-written commands
> elsewhere in this README still use the hyphen, because that is what answers
> here; use whichever `sg_compose` picks on yours (`. ./platform.sh &&
> sg_compose`).

---

## The field assistant is called StratiField

The component on the phone is **StratiField**, and its repository is
`stratigraph-stratifield`. Since the afternoon of 30 November the service is `stratifield`, the
container `em-dev-stratifield`, the image `stratifield:dev`, and the settings
are `EM_STRATIFIELD_*` — with the old `EM_CHATBOT_*` still honoured, so an
`.env` written last week keeps working and the node says so once at start-up.

Three names stay as they were, each for a reason worth knowing. The volume is
still `chatbot_data`, because renaming a volume does not move what is inside
it: Docker would make a new empty one and the recordings would stay in the old
one in silence. The key `chatbot` in `/v1/handoff` and the key
`stratigraph-chatbot` among the node's offered services are **published** —
clients send them and pages translate by them — so they change in a round of
their own, where both names are served for a while. And the OIDC audience
`em-chatbot` lives in realms that are already installed.

The **folder of the checkout** is the one thing a person has to get right, and
it is a setting now. By default the stack looks beside itself for
`../../stratigraph-stratifield`. If yours is somewhere else — or is still
called `stratigraph-chatbot`, which `fcn-get.sh` will notice and tell you —
point at it once:

```bash
export STRATIFIELD_DIR=../../stratigraph-chatbot   # or any path you like
./fcn-up.sh
```

### StratiField on one more network — `EM_STRATIFIELD_EXTRA_NETWORK`

Optional, empty by default, and for one case: a container StratiField must call
**by name** that is reachable only from inside another compose project's
network. The real one (class-C node, 29 December 2026): ARC's diary backend
listens only on the host's `127.0.0.1:5011`, so `host.docker.internal` does not
reach it. StratiField joins ARC's network and calls the backend on the
container's port. In `.env.dev`:

```bash
EM_STRATIFIELD_EXTRA_NETWORK=stratigraph-diario_default
EM_STRATIFIELD_ARC_OFFLINE_URL=http://stratigraph-diario-backend-1:5000
```

`./fcn-up.sh` then adds `docker-compose.extra-network.yml`, which declares the
`stratifield` service on that network as an external one, so the link comes
back every time compose recreates `em-dev-stratifield` — a
`docker network connect` given by hand vanished each time. The default network
keeps its name (`em-dev_default`): the file does not redeclare it.

- **Empty**: the file is not added and the rendered compose is identical to
  before, byte for byte.
- **The network does not exist** (ARC is off, or starts after the node): the
  file is not added — an external network that is missing would make the
  whole `up` fail — and the script prints the `docker network connect` to give
  once ARC is up. The rest of the node comes up.
- **One service by hand** keeps the network only with the same file:

  ```bash
  docker compose --env-file .env.dev -f docker-compose.dev.yml \
    -f docker-compose.extra-network.yml up -d stratifield
  ```

  (plus `-f docker-compose.images.yml` / `-f docker-compose.field.yml` if the
  node uses them). Without it the container comes back without the network,
  and the next `./fcn-up.sh` puts it back.

The way that would make all this unnecessary is ARC's backend listening beyond
`127.0.0.1`; that is ARC's compose, not this one. More in
`docs/ARC-SPEECH-MOCK.md`.

## Install — the step that was missing, and it comes first

**`docker-compose.dev.yml` builds from THREE repositories side by side.** Clone
only `stratigraph-server` — which is what this README describes — and the first
`up` ends with

```
unable to prepare context: path "/home/paul/stratigraph-stratifield" not found
```

Measured on the Pi: **that message arrived after five images had been pulled.**
A check costing one `test -d` came after all the work it made pointless.

```bash
cd dev-stack
./fcn-install.sh                # check and prepare, then it tells you what to run
./fcn-install.sh fcn.local      # …and teach THAT name to the realm too
./fcn-install.sh --dry-run      # say what it would do, change nothing
```

What it guarantees, in order of cost:

| | |
|---|---|
| the three repositories side by side | **clones** the missing ones |
| `.env.dev` exists | prints the line; does **not** create it |
| Docker answers, a compose exists | names what is missing; installs nothing |
| `em.localhost` resolves | prints the `/etc/hosts` line; does **not** write it |
| the primary name is known to the realm | renders it before `up` |

**It never runs `sudo`**, never adds an apt repository, never touches
`/etc/hosts` and never starts or stops a container. Adding a package source to
somebody's machine is that person's act; so is a line in `/etc/hosts`. The
script says the line — the same doctrine as `fcn-trust-ca.sh`, which prints the
system command instead of running it.

**Idempotent.** Run it again on a machine that is fine and it changes nothing
and says so.

**Where the repository addresses live: one place.** Which directories are needed
comes from the compose's own `context:` lines; where they are cloned from comes
from `x-sibling-repos` in the *same file*. There is no list inside the installer
— a test asserts there is no `github.com` in its code — and if a new `context:`
has no URL beside it, the gate goes red instead of the installer cloning
nothing.

> `fcn-up.sh` carries the same `test -d` check, because it is the command people
> actually type. A check that exists only on the documented path protects only
> the documented path.

---

## Up

```bash
cd dev-stack
cp .env.dev.example .env.dev
docker-compose --env-file .env.dev -f docker-compose.dev.yml up -d --build
```

That builds StratiGraph Server and StratiGraph Catalog from their own `Dockerfile`s and starts the
rest: RustFS, a one-shot that **creates the bucket**, Keycloak with the **dev
realm imported**, Cantaloupe for IIIF, **Postgres for the room documents**, and
the two services pointed at all of them. First run takes a few minutes (the image builds); after that it is seconds
— **~15 s** for a full `up -d`, measured.

| what | where | credentials |
|---|---|---|
| StratiGraph Server (the room) | <http://localhost:8000/v1/health> | a bearer token (below) |
| StratiGraph Catalog (the studies) | <http://localhost:8010/health> | idem |
| RustFS console | <http://localhost:9001/rustfs/console/> | `RUSTFS_ACCESS_KEY` / `RUSTFS_SECRET_KEY` from `.env.dev` |
| RustFS S3 API | <http://localhost:9000> | idem |
| Keycloak | <http://localhost:8085> | `admin` / `admin` |
| Cantaloupe (IIIF) | <http://localhost:8182/iiif/3> | none — public by design |
| Postgres (the room documents) | `localhost:5433` | `em` / `em`, database `em_documents` |
| NodeODM (the photogrammetric engine) | <http://localhost:3010> — its own dashboard; the server dials `http://nodeodm:3000` | none — NodeODM has no auth, which is why the port is on `127.0.0.1` only |

**The photogrammetric engine is on by default, since 23 December 2026.** E.D.
decided that NodeODM belongs to the stack on every node — the field Mac and the
institutional Pi alike — so that no node has to be customised to reconstruct a
model: the same `up`, the same `./fcn-up.sh`, and the engine is there. It is not
free. The image (`opendronemap/nodeodm:3.6.2`, amd64 and arm64) takes **2.8 GB
on disk**, about 0.8 GB to download, and its working area grows by a GB or two
for each reconstruction until the cleanup window — sixty minutes,
`NODEODM_CLEANUP_AFTER` — sweeps it away. A machine that does not have that room
says so with one line in `.env.dev`, `NODEODM_ENABLED=false`: the server then
reports the engine *off by choice* rather than *unreachable*, and `fcn-up.sh` and
`fcn-install.sh` neither download nor start it. Typing compose by hand, as
above, the same thing is `up -d --scale nodeodm=0`. It runs one reconstruction
at a time, with ODM held to one thread (`NODEODM_MAX_CONCURRENCY=1`, the value
measured on the Pi 5); a bigger machine can raise that.

**The twinning address, written once (27 December 2026).** On a node with
`EM_NODE_KIND=institutional` in `.env.dev`, `./fcn-up.sh <host>` writes
`EM_TWINNING_URL=https://<host>:8443/em` in `.fcn-indirizzo.env`, so a twinning
ticket tells the field where to answer however the request arrived; an
`EM_TWINNING_URL` already said in `.env.dev` or in the environment is kept as it is
(for instance the numeric address, when the field cannot resolve `<host>.local`).

Postgres is **the house of the documents** (`app/documents.py`): one row per
`(project_id, revision)`, so a room's history is a set of addressable states and
not only a sequence of operations in the oplog. `raw bytea` is the only column
written; `doc jsonb` and `sha256` are `GENERATED ALWAYS … STORED`, because `jsonb`
normalises — it reorders keys and drops duplicates — and a digest computed on the
normalised form would not be the digest of the file that came in. Look inside it
with:

```bash
docker exec -it em-dev-postgres psql -U em -d em_documents -c "SELECT project_id, revision, sha256, octet_length(raw) FROM documents ORDER BY project_id, revision"
```

### Moving in — the documents that were already there

A stack that ran before tonight has its rooms as `<room>.em.json` files in the
`em_data` volume, and the new store has never seen them: **those rooms would open
empty.** One command moves them in, and it is safe to run twice — a project that
already has rows is not touched:

```bash
docker exec em-dev-server python -m app.documents --dry-run   # says what it would do
docker exec em-dev-server python -m app.documents             # does it
```

It inserts **the bytes of the file**, not a re-serialisation, so the digest of a
document that moves in is the digest it always had. Nothing is deleted: the same
directory also holds the ACLs, the invites and the oplog, and a move that carries
one thing out is not entitled to tidy up around it.

Measured on this machine: 122 documents in, 122 rows out, every one of them byte
for byte and digest for digest identical to its file.

What does **not** live there, and the split is the point: the **bodies** (glb,
pdf, tilesets, images) stay in RustFS, addressed by their digest; the **oplog**
stays in the `em_data` volume beside the ACLs and the invites, because a replay
log is a different question from a versioned document. `EM_SNAPSHOT_DIR` is
therefore still set, and the server passes it to the store as `journal_root`.

Two more behind profiles: **Caddy** on <https://em.localhost:8443> (`--profile
https`) and **CouchDB** on <http://localhost:5985> (`--profile couchdb`).

> Verified on this machine with **Colima 0.10.3**, **Docker 29.6.1** and
> **Docker Compose 5.3.0** (the standalone `docker-compose`).

**Why 8085 and not 8080.** 8080 is a busy port on a developer's Mac — this one
already had a Moodle container on it. Every port is a variable in `.env.dev`;
change it there if one collides, nothing else needs to know.

Check what came up:

```bash
docker-compose --env-file .env.dev -f docker-compose.dev.yml ps
curl -s http://localhost:8000/v1/health | jq
```

A healthy stack answers `"auth": "keycloak"` and
`"asset_store": "s3 (http://rustfs:9000, bucket em-assets)"`. If it says
`dev-no-auth` or `memory`, StratiGraph Server did not get its environment — look at
`docker logs em-dev-server`.

---

## A token, without clicking

The dev realm (`keycloak/realm-em-dev.json`, explained in
[`keycloak/README.md`](keycloak/README.md)) seeds a client and a user, so a token
is one `curl`:

```bash
curl -s -X POST http://localhost:8085/realms/em-dev/protocol/openid-connect/token \
  -d grant_type=password -d client_id=em-server -d client_secret=em-dev-secret \
  -d username=dev -d password=dev | jq -r .access_token
```

`client_credentials` works too (the client has service accounts enabled), but the
password grant is what a human wants: the token then carries the dev user's
**ORCID iD**, so what you publish is *signed* rather than merely dated.

```bash
TOKEN=$(curl -s -X POST http://localhost:8085/realms/em-dev/protocol/openid-connect/token \
  -d grant_type=password -d client_id=em-server -d client_secret=em-dev-secret \
  -d username=dev -d password=dev | jq -r .access_token)

curl -s -X PUT "http://localhost:8000/v1/rooms/demo/asset?media_type=model/gltf-binary" \
  -H "Authorization: Bearer $TOKEN" --data-binary @model.glb | jq
```

The answer's `ref` is `sha256:<hex>` — **the digest of the bytes you sent**. That
is the object's name in the bucket (visible in the RustFS console under
`em-assets`), which is what makes the reference verifiable and dedup free.

### Rooms that look like nobody's (the identity changed on 25 December 2026)

The `dev` user used to be «Dev User» with the iD `0000-0002-1825-0097` — ORCID's
own documentation iD. On 25 December it became **«Test editor A»,
`0000-0000-0000-001X`**: an iD of the block ORCID does not issue, so a test
identity points at nobody. Two of the realm's other users moved the same way,
and for the same reason: their iDs resolved to real strangers.

**Rooms created before that keep the old owner.** On a node that already had
rooms this shows up at once: `dev` is a member of nothing, `GET
/v1/rooms/{id}/sync-plan` answers `403 not a member`, while `POST
/v1/rooms/{id}/sync` still works because that user is an operator. Nothing is
lost — the rooms and their bytes are where they were, and the node's own log
records every rescue.

Two gestures repair it, and the second is the one for a node with many rooms:

```bash
# one room, as an operator: hand it to an identity that exists
curl -s -X PUT -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"orcid": "0000-0002-5065-7970"}' \
  http://localhost:8000/v1/admin/rooms/<room>/owner

# all of them at once, with a look before the leap
./dev-stack/riassegna-stanze.sh --to 0000-0002-5065-7970 --dry-run
./dev-stack/riassegna-stanze.sh --to 0000-0002-5065-7970
```

The rescue route is for a room **nobody** can manage, and it answers `409` while
somebody still can. So if the old identity is still in the node's own list of
people — which it is on a node that was never cleaned — either take it off first
(`DELETE /v1/admin/people/<old iD>`) and run the script again, or hand the rooms
over from the owner with `PUT /v1/rooms/{id}/members/<new iD> {"role":"owner"}`.
The script says which of the two you are in before it writes anything; measured
on this Mac on 26 December, 141 live rooms were in that state.

On a stack created after that date there is nothing to repair: the rooms are
born under the new identity.

---

## The smoke test — the proof that the object store is real

```bash
python dev-stack/smoke.py       # from the repo root
```

It takes a token, uploads an asset, **opens the bucket itself** to check the
object is there (StratiGraph Server's own word is not proof), downloads it, checks that
an unauthenticated request is refused, and finally runs
`s3dgraphy.api.promote_resource` against the URL StratiGraph Server serves — verifying
that the URL written into the graph really serves those bytes and that they hash
to the checksum the graph recorded.

Anything it cannot measure is printed as `SKIPPED` with the reason. A skip means
"not measured", never "passed".

---

## The catalogue — studies beside the rooms

`StratiGraph Catalog` publishes **studies** (em.json containers) out of the same bucket,
under the `studies/` prefix, against the same realm. It is a **reference**
implementation of the contract 3DR will build the production Catalog against —
see `stratigraph-catalog/README.md`.

```bash
docker-compose --env-file .env.dev -f docker-compose.dev.yml up -d --build StratiGraph Catalog
curl -s http://localhost:8010/health | python3 -m json.tool
```

**Register a study** (any em.json container; the card is derived from it, and
`visibility` is read from its header — it is not a parameter):

```bash
TOKEN=$(curl -s -X POST http://localhost:8085/realms/em-dev/protocol/openid-connect/token \
  -d grant_type=password -d client_id=em-server -d client_secret=em-dev-secret \
  -d username=dev -d password=dev | python3 -c 'import sys,json;print(json.load(sys.stdin)["access_token"])')

curl -s -X POST http://localhost:8010/catalog/studies \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  --data-binary @my-study.em.json | python3 -m json.tool
```

**Search it**, in either view:

```bash
curl -s 'http://localhost:8010/catalog/studies?q=sarmizegetusa' | python3 -m json.tool
curl -s 'http://localhost:8010/catalog/studies?view=hdt'        | python3 -m json.tool
```

A study whose header says `visibility: public` answers **without** a token; a
restricted one is 401 without and 200 with. An anonymous listing shows the public
studies rather than a 401 — discovery is the point — and does not leak the rest.

**The smoke**, which is where the architecture is actually proved:

```bash
python dev-stack/smoke_catalog.py
```

It registers two studies, verifies the containers are objects in the S3 bucket by opening
the bucket itself, searches by author / text / digital twin, checks the HDT view
groups two campaigns of one monument, fetches the container back byte-identical,
checks that `/ttl` is in **publish mode** (a deleted US is absent from the
triples while still present in the em.json), exercises the visibility rule, and
finally **empties the index and rebuilds it from the object store** — the claim
that the index is a projection, executed rather than asserted.

To exercise the **deploy** index instead of the dev one, bring up CouchDB and
uncomment the three `COUCHDB_*` lines in the `StratiGraph Catalog` service:

```bash
docker-compose --env-file .env.dev -f docker-compose.dev.yml --profile couchdb up -d
```

---

## Relaunch — the three cases, and which one you want

This is the part that gets forgotten between sessions, so here it is by symptom.
All three were **executed on this machine**, in this order, and the timings are
what they took here.

### 1 · It was only stopped (`Exited 0`) → `start`

```bash
docker-compose --env-file .env.dev -f docker-compose.dev.yml start
```

**~6 seconds**, and **everything is still there**: the bucket, the room
documents, the realm, the catalogue's studies. This is the normal morning
command — the containers still exist, they were merely not running.

You can tell this is your case because `docker-compose … ps -a` lists the
containers with `Exited`.

### 2 · The containers are gone, the data is not → `up -d`

```bash
docker-compose --env-file .env.dev -f docker-compose.dev.yml up -d
```

**~15 seconds.** `down` removes the containers and the network but **keeps the
named volumes**, so `up -d` recreates the containers around the same data.
Verified: after `down` + `up -d`, `mostra` still answers 200 and `scavo` still
answers 401, and the IIIF smoke passes without re-uploading anything.

Add `--build` when you changed a `Dockerfile` (not when you changed application
code: `app/` is mounted).

> **The profile trap.** `down` only touches the services of the profiles you
> name. Bringing the stack down while the `couchdb` profile is up leaves that
> container running and the network un-removable — the message is `Network
> em-dev_default Resource is still in use`, which reads like a bug and is not.
> Name the profiles when you mean everything:
> `--profile https --profile couchdb down`.

### 3 · The volumes were dropped too (`down -v`) → `up -d`, then re-seed

```bash
docker-compose --env-file .env.dev -f docker-compose.dev.yml up -d
```

What comes back **by itself**, because it is seeded by the stack: the **bucket**
(the `rustfs-init` one-shot) and the **realm** (Keycloak's import). Measured
straight after a `down -v`: `/v1/health` says `auth: keycloak` and
`asset_store: s3 (…)`.

What does **not** come back, and how to put it back:

```bash
python dev-stack/smoke.py            # re-uploads a test asset, checks the arc
python dev-stack/smoke_iiif.py       # re-uploads the demonstration IMAGE
python dev-stack/seed_rooms.py       # the two rooms: mostra (public) / scavo (restricted)
```

No restart: the seed goes through the API (`POST /v1/rooms`, then operations),
so a room that is open receives the seed as it would any other edit.

Then the visibility rule answers again — this is the check that tells you the
re-seed worked:

```bash
curl -s -o /dev/null -w '%{http_code}\n' http://localhost:8000/v1/rooms/mostra/iiif/img-1/manifest  # 200
curl -s -o /dev/null -w '%{http_code}\n' http://localhost:8000/v1/rooms/scavo/iiif/img-1/manifest   # 401
```

Also gone with `-v`: **Caddy's internal CA** (`caddy_data`). If you had trusted
it in the system keychain, that trust now points at a root that no longer exists
— extract and trust the new one (see the https section below).

---

## Down

```bash
docker-compose --env-file .env.dev -f docker-compose.dev.yml stop     # keep everything, fastest restart
docker-compose --env-file .env.dev -f docker-compose.dev.yml down     # remove containers, KEEP the data
docker-compose --env-file .env.dev -f docker-compose.dev.yml --profile https --profile couchdb down -v   # throw the data away
colima stop                                                            # frees the VM's CPU/RAM
```

`-v` throws away the bucket, the room documents, the catalogue's index and the
CA. Leave it off to keep them between sessions; reach for it when you want to
prove the stack comes up from nothing (and then re-seed as in case 3 above).

---

## When something is wrong

| symptom | cause |
|---|---|
| `Cannot connect to the Docker daemon` | Colima is not running, or the context is `default` — `colima start`, `docker context use colima` |
| Keycloak exits at boot with a Jackson error | an unknown key in `realm-em-dev.json`. The importer is strict: **no comments in that file** (that is why its notes live in `keycloak/README.md`) |
| `403 … the token's audience does not include 'StratiGraph Server'` | the realm's audience mapper is missing. It is the single most common reason a correct-looking token is refused |
| `401` with a token that looks fine | the issuer. A token minted through `localhost:8085` says `iss: http://localhost:8085/...`; StratiGraph Server is configured with exactly that spelling and fetches the JWKS over the internal `keycloak:8080`. Change one and you must change the other |
| StratiGraph Server exits saying the store is *half configured* | three of the four `EM_ASSET_S3_*` variables. It refuses rather than falling back to a local directory nobody backs up |
| a port is already taken | change it in `.env.dev` — every port in the compose file is a variable |

---

## Versions this was verified on

Colima 0.10.3 · Docker 29.6.1 · docker-compose 5.3.0 (standalone) ·
RustFS 1.0.2 · Keycloak 24.0.4 · macOS aarch64.

---

## The image layer (IIIF)

The stack also runs **Cantaloupe**, a IIIF Image API server, reading the **same
S3 bucket** with the asset's `sha256` as the identifier. Nothing is copied,
nothing is imported, and there is no thumbnail pipeline: a thumbnail is a size
request, a deep-zoom tile is a region request, and the crop of an annotated
region is a URL.

```bash
HEX=<the sha256 of an uploaded image>            # the `sha256` field of the PUT answer
curl -s http://localhost:8182/iiif/3/$HEX/info.json | jq '{width, height, profile}'
open  "http://localhost:8182/iiif/3/$HEX/full/!400,400/0/default.jpg"   # thumbnail
open  "http://localhost:8182/iiif/3/$HEX/pct:10,10,30,20/max/0/default.jpg"  # a region
```

Two spellings that are **measured, not guessed** (both cost an afternoon):

* the size `full` is deprecated in Image API 3 — Cantaloupe answers **400**. Use
  `max`;
* any size **above** the source is also a 400, including the `!w,h` confine form
  and the `^` upscale form. So a thumbnail asks `!400,400` (at most this big) and
  a viewer asks `max` until `info.json` tells it how big the image really is.

```bash
python dev-stack/smoke_iiif.py     # the whole arc, measured
```

It uploads an image, checks Cantaloupe serves `info.json` / a thumbnail / a
region crop for it, puts a graph with two annotation regions into a room through
the op stream, and asks StratiGraph Server for the **IIIF Presentation manifest** — whose
canvas is sized from the real `info.json` and whose annotations are the graph's
regions as **W3C Web Annotations**.

**In EMStudio**: Settings → *Immagini (IIIF)* → `http://localhost:8182/iiif/3`.
The shelf and the resource cards then show thumbnails, and the annotator loads
the picture through the Image API.

---

## HTTPS in locale (profilo `https`) — la stessa forma dello staging

Due prove end-to-end erano bloccate non dalla logica ma da `http://localhost`: un
viewer IIIF ospitato non può leggere un manifest in chiaro da una pagina https
(mixed-content), e un token in query si difende solo dietro TLS. Il dev-stack
prende quindi **la stessa forma del deploy**: un host, TLS terminato da **Caddy**,
rotte per path.

```bash
cd dev-stack
docker compose --profile https --env-file .env.dev -f docker-compose.dev.yml up -d
```

| rotta | va a | uguale a produzione? |
|---|---|---|
| `https://em.localhost:8443/em/*` | StratiGraph Server | sì (`handle_path`) |
| `https://em.localhost:8443/iiif/*` | Cantaloupe | sì (`handle` — la versione sta nel path) |
| ~~`https://em.localhost:8443/assets/*`~~ | — | tolta il 25 dic 2026 (MICRO-DTC3): nessuna strada diretta al bucket; i byte passano da `/em/v1/assets/sha256:<hex>` o dalla rotta della stanza. In `heriverse-ansible` c'è ancora |
| `https://em.localhost:8443/auth/*` | Keycloak | sì |

Il certificato lo emette la **CA interna di Caddy**. È l'unico gesto che questo
stack non può fare da sé, perché tocca il portachiavi di sistema:

```bash
# 1. estrai la radice (il volume la conserva fra i riavvii)
docker cp em-dev-caddy:/data/caddy/pki/authorities/local/root.crt /tmp/caddy-root.crt

# 2. senza fidarsi di nulla: curl la accetta su richiesta
curl --cacert /tmp/caddy-root.crt https://em.localhost:8443/em/v1/health

# 3. per il BROWSER serve la fiducia di sistema (chiede la password)
sudo security add-trusted-cert -d -r trustRoot \
  -k /Library/Keychains/System.keychain /tmp/caddy-root.crt
```

Senza il passo 3 `curl --cacert` funziona e i browser no — ed è esattamente il
confine: **un host di staging con un certificato pubblico non ha questo
problema**, ed è la stessa identica configurazione (stesso Caddy, stesse rotte,
`heriverse-ansible/role/templates/Caddyfile.j2`) con un dominio vero. Accendere
quell'host è un'azione ops; il percorso è provato qui.

Nota: `em.localhost` risolve a 127.0.0.1 su macOS. Se la tua rete se lo mangia,
`--resolve em.localhost:8443:127.0.0.1` per curl, o una riga in `/etc/hosts`.
