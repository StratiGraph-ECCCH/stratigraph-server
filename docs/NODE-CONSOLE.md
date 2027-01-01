# The node console, and how a panel is added

`app/node_admin/` is the operator's instrument panel: one HTML page, one
stylesheet, no build step. It exists because a node has questions nobody's room
can answer — *is every service up, what is the bucket holding, who is in the
rooms I never declared* — and because those questions must not be answerable by
whoever owns a room.

Two things are worth writing down: the shape of a module, and the two properties
that shape protects.

## Signing in

The console authenticates against **this node's own realm** (Authorization Code
+ PKCE) and holds the token in memory for the tab. `GET /v1/auth-config` tells the
browser where the realm is and which **public** client to use (`em-console`);
`app/node_admin/auth.js` does the flow. Three properties worth keeping:

* **no secret in the page** — that is what PKCE is for, and the node's own
  `StratiGraph Server` client (confidential, no standard flow) is deliberately not the one
  the browser uses;
* **nothing is stored** — the access and refresh tokens live in memory; the PKCE
  verifier has to survive the redirect, so it goes in `sessionStorage` and is
  deleted the moment the code is exchanged;
* **the capability does not move into the client** — signing in says who you are,
  `/v1/admin/whoami` still says whether you may administer this node.

The pasted-token box remains as the fallback (dev, or a realm outage).

### The door, and which button is the big one (1 Jan 2027)

The signed-out page (`showSignIn()` in `console.js`) draws its ways in from
`/v1/auth-config`, and only one of them is ever the big blue button
(`porta-main`) that a person on a dig should press:

| `/v1/auth-config` | the big button | below it |
|---|---|---|
| ORCID ready, no sign-in by name | «Accedi con ORCID» | «Sul campo, senza rete: accedi con la password del nodo» (`porta-local`), if `field_password` |
| ORCID ready, sign-in by name (`field_sign_in`) | «Accedi» under the name form, then «Accedi con ORCID» | the same `porta-local` line |
| no ORCID (`orcid_idp` empty or `orcid_idp_ready: false`), no sign-in by name | «Accedi con l'account del nodo» — the realm is the only way | — |
| no ORCID, sign-in by name | «Accedi» under the name form, alone | «Accedi con l'account del nodo» as a small line at the bottom (`porta-foot`, `porta-account`), beside «Incolla invece un token» |

The realm way is never called «Accedi» on its own: it is the node's account
(the one the managers use), and it says so. It used to fall back to a bare
«Accedi» styled exactly like «Entra», and on a field node without ORCID — the
one people reach by scanning a QR — the page showed two identical buttons with
two synonyms (E.D., 1 Jan 2027). «Sul campo, senza rete…» appears only with
ORCID because without it the big button already opens the same realm page.
The name form's button said «Entra» until the afternoon of 1 Jan 2027: it now
says «Accedi» («Log in»), because «Accedi» is for the node and «Entra» for a
room (E.D., 25 Dec 2026; MICRO-angolo-1). The two ways stay different: the
short «Accedi» is the form's, the realm way keeps its long name. In English the
door says «Log in» throughout.
Tested in a real browser by `tests/test_due_pulsanti_uguali_sulla_porta.py`.

### The node's card, in Node Health (1 Jan 2027)

Under «What kind of node», the card says whose child the node is (from the
accepted twinning) and has one line, «Who manages this node», that the manager
writes — a person or an office — with the sentence that the card is public and
anybody reads it. Empty until written. `GET, PUT /v1/admin/node-card`.

While the line is empty, on a field or institutional node, the same card lists
the advice `no-manager` with the others on the kind of node (`info`, like the
missing name): «Nessuno ha scritto chi gestisce questo nodo…» / «Nobody has
written who manages this node…», with where to write it. On a field node the
sentence adds that «not on the list», the answer of the login by name, points
nowhere. It goes away as soon as the line is saved. The preflight says the same
sentence as `preflight: advice — …`, in both outcomes and never as a reason not
to start. A personal node is not told (1 Jan 2027, MICRO «le parole e un
consiglio»).

### The three verbs (1 Jan 2027)

«Verifica la firma» / «Verify the signature» is ORCID alone; «Accedi» / «Log
in» is the node; «Entra» / «Enter» is a room. Since the MICRO «le parole e un
consiglio» the whole English console says «Log in» and «Log out» (no «Sign in»,
«sign-in», «signed in» left in `en`), and the Italian one says «Accedi» and
«accesso» where it spoke of the node with «Firma», «firmato» or «entrare» (the
fallback button, the gate, the realm line, the Field panel's reset, the
enrolment page). «Firma» stays where it means signing the work, «Entra» where
it means a room. The partners' languages are left empty and fall back to
English, as always: nobody writes them by hand. `tests/test_le_parole_e_un_consiglio.py`
keeps `en` free of «sign in».

## The shape

A module is **three things and nothing else**:

1. a file `app/node_admin/modules/<name>.js`;
2. one line in `app/node_admin/boot.js` — `import "./modules/<name>.js";`
3. an operator-scoped endpoint `GET /v1/admin/<name>` it fetches, and a
   read-mostly render of the answer.

```js
// app/node_admin/modules/<name>.js
import { api, escapeHtml, register } from "../console.js";

async function render(root) {
  const report = await api.get("/admin/<name>");   // `api` carries the token
  root.innerHTML = `<h1>…</h1>`;                   // …and the /v1 base path
}

register({ id: "<name>", title: "<Title>", render });
```

That is the whole extension story. **`console.js` does not change to admit a
module** — it holds the token, calls the node, and shows one registered panel at
a time. It never learns a module's name.

Asserted, not asked for politely:
`tests/test_node_admin.py::test_a_module_is_admitted_without_the_shell_knowing_its_name`
reads the files and fails if the shell names a module, or if a module in
`modules/` is not imported by `boot.js` — a panel nobody imports is a panel that
silently is not there.

### Why `boot.js` exists at all

The ordering used to live in the shell as `await import("./modules/…")`. Each
module imports `register` from the shell, so that was a circular import *with a
top-level await* — and those deadlock **silently**: the page said "Loading…" for
ever and logged nothing. It was found by opening the page, not by reading the
code. `boot.js` is the one file that knows which modules exist; the dependency
now points one way (module → shell) and `boot()` runs after they have registered.

### The rules a module lives by

* **read-mostly.** An action is allowed, but it is gated by the same capability
  and confirmed by name — `Rooms`' archive asks for the room's id back,
  because on a page listing other people's workspaces one click is not consent.
* **no colours.** Every colour comes from the tokens in `console.css`. A module
  that wrote a hex value would be a second palette.
* **no secrets.** The endpoint decides what leaves the process; a module renders
  what it is given and never reaches for the token.
* **one endpoint.** A panel that fans out into five calls is a panel whose
  loading state is a lie.

## The panels

| module | endpoint | what it answers |
| --- | --- | --- |
| `home.js` | `GET /v1/rooms`, `GET /v1/whoami` | the rooms you have a role in, and creating one — the one panel a person who is not an operator sees |
| `rooms.js` | `GET /v1/admin/rooms` | every room on the node, `implicit` ones included, with members, roles, invitation links and the lifecycle: archive, trash, a new owner |
| `people.js` | `GET /v1/admin/people`, `POST|DELETE /v1/admin/people/{orcid}/trial` | who the node knows, their profile and field password, the **trial users** (1 Jan 2027: a red «trial user» tag, a filter, and the tab «Utente di collaudo» — the mark with a reason and an explicit confirmation, or removing it; on an institutional node the password tab appears for them only), and the node's log |
| `groups.js` | `GET /v1/groups` | the teams, and the rooms where each holds a role |
| `permissions.js` | `GET /v1/admin/people`, `GET /v1/admin/rooms`, `GET /v1/groups` | who holds which role in which room, read only |
| `sincronizzazione.js` | `GET /v1/admin/twinning`, `GET /v1/admin/sync/auto`, `GET /v1/rooms/{id}/sync-plan`, `GET /v1/admin/people` | the pair of nodes, said from the node you are on (institutional: «Add a field node», with the estimate before leaving; field: «Connect this node to the centre», with what the centre keeps for it, the room here and there, the time at the measured speed, and «Bring everything here now»; undeclared: both sides, as before): issuing and importing the twinning ticket (the fingerprint big, the receipt), the gestures by hand — the key, the trust list, the address, the test knock and the people package (`people_package.js`: «Trasferimenti» until 28 Dec 2026, whose address `#transfers` lands here), the policies (with the clock of this node in words — how far off it was against which node and when, or that it is not known — and, on a field page, the window offered only after a first round with its peer: 28 Dec 2026), what is where per room read now from the plan (safe there, only here, in transit, nowhere, to take), «send now» with the plan first, and the people verified, not verified and reconciled |
| `storage.js` | `GET /v1/admin/storage`, `GET /v1/admin/assets` | the stores by name, the space of each room, missing containers, orphan digests, and the files one by one |
| `trash.js` | `GET /v1/admin/trash` | the rooms and files in the trash, until when, and taking them back |
| `health.js` | `GET /v1/admin/health`, `GET /v1/admin/node-kind` | per-service state with latency, what the bucket holds, the versions in view, and what the node's kind still lacks |
| `ai_feedback.js` | `GET, PUT /v1/admin/ai-feedback`, `POST /v1/admin/ai-feedback/export` | «AI feedback» (1 Jan 2027): the node's switch and which mechanisms it collects (what the card tells the clients), per mechanism how many thumbs up and down and the share, the trend per version (engine, engine version, phrasebook), the latest comments, and the export for the phrasebook task force or ARC — the feedback, and the recordings it names only where consent is on, with the room. Pseudonymous: a speaker code, never an ORCID (`docs/AI-FEEDBACK.md`) |

### The trial users, big and red (E.D., 1 Jan 2027)

«Ci sono gli utenti collaudo attivi, bello rosso, grosso, in modo tale che uno
si ricorda di spegnerli.» While the register holds trial users (`GET /v1/node`
→ `trial.on`, a number the node counts, `app/trial.py`), every panel carries a
fixed notice right under the bar (`#trial-users`, `role="alert"`): white on the
theme's warning red, larger and heavier than the text around it, in the
node's own words (Italian to whoever reads Italian, English to everybody
else). It cannot be closed: it goes away when the last trial user does —
deleted, or their mark removed in People, after which the console re-reads the
card (`refreshTrial`) and the notice follows. The node's checks (Health) open
with `trial-users`, and with `trial-var-retired` when `EM_NODE_TRIAL` is still
set: that variable, the «trial mode» of 29 Dec 2026 – 1 Jan 2027, does nothing
any more, and the notice of that mode is gone with it.

### Declared, and deliberately not built

Named in `boot.js` with the endpoint each will fetch — and **not shipped**,
because a nav entry that opens an empty panel is worse than one that is not
there:

| planned | endpoint | what it would answer |
| --- | --- | --- |
| `corpus.js` | `GET /v1/admin/corpus` | the resident DTC register: how many acts, by whom, which digests carry rights |
| `iiif.js` | `GET /v1/admin/iiif` | Cantaloupe: cache size, derivatives held, `forward_auth` refusals |
| `catalog.js` | `GET /v1/admin/catalog` | StratiGraph Catalog: indexed studies, last reindex, what the index disagrees with |
| `drift.js` | `GET /v1/admin/drift` | datamodel drift across the consumers (Health already shows this node's half) |

`tests/test_node_admin.py::test_the_next_panels_are_declared_and_not_half_built`
keeps that honest: each is named with its endpoint, none exists as a file, and
each endpoint answers 404.

## Node Health, in particular

`GET /v1/admin/health` probes StratiGraph Server itself, the S3 store (`s3`), Keycloak, IIIF,
StratiGraph Catalog, StratiField (`stratigraph-chatbot`) and the photogrammetric
engine (`nodeodm`), and reports **five states**:

| state | means |
| --- | --- |
| `ok` | answered, and answered well |
| `degraded` | answered, but not usefully — a realm that publishes **no signing keys** verifies no token, and `ok` would send the operator looking in the wrong place |
| `unreachable` | did not answer inside the deadline |
| `not configured` | nobody asked for it here. **Not a failure** — a node with no Catalog is not a broken node, and painting it red teaches an operator to ignore the colour that matters |
| `off by choice` | the deployment switched it off on purpose (today the photogrammetric engine, `NODEODM_ENABLED`): not dialled, and the row says how to switch it on |

Two things it gets right on purpose, both because the naive version was measured
first:

* **an HTTP status is an answer.** A 404 from a service that is up and a
  connection that never happened are different facts; collapsing them is how a
  health page cries wolf.
* **the bound is a wall clock, not a socket option.** `urlopen(timeout=N)`
  bounds *one connection attempt*; a black-holed address or a name with sixteen
  addresses behind it walks straight past it. So each probe runs in a **daemon
  thread** joined with a deadline (`EM_HEALTH_DEADLINE`, default 2.5 s). Written
  with `with ThreadPoolExecutor(...)` it would have *looked* bounded and still
  hung, because the context manager exits through `shutdown(wait=True)`; written
  with a non-daemon worker the report came back in 1.01 s and the **process**
  took 30 s to die. Both were measured. A probe that overruns is abandoned and
  ends at its own socket timeout — worst case one abandoned thread per
  unreachable service per page load, which is declared here rather than hidden.

The probes are sequential: seven services × 2.5 s is a 17.5 s worst case that
nobody sees, because a service that is *down* answers in milliseconds
(connection refused), and a pool of pools is a way to make the health endpoint
the thing that falls over.

Knobs: `EM_HEALTH_DEADLINE` (wall clock per probe), `EM_HEALTH_TIMEOUT` (socket
timeout inside it, lower so a well-behaved failure reports itself),
`EM_HEALTH_COUNT_CAP` (how many objects the bucket listing counts before it says
`truncated` — a count that stopped at the cap without saying so would be a wrong
number wearing a right one's clothes).

The page prints **hosts, never URLs**: an S3 endpoint can carry credentials in
its userinfo, and a health page is a screenshot waiting to happen
(`test_the_page_never_prints_a_credential`).

### What class of machine, at the top (29 Dec 2026)

The first card of **Node Health** says what class of node this machine is —
«Questa macchina è un nodo di classe B», or «non arriva alla classe A» — and
what to expect, in words for an archaeologist who has just switched a computer
on: the time of spoken commands **measured here** (not the table's), the
command mode, diary yes or no, local model yes, no or «to be measured»,
photogrammetry. Below that, the notes: whether the voice test is missing and
what having it would change, Windows with WSL declared as such, whether the
diary models (about 3.5 GB) are already downloaded, and the free space with the
largest file a synchronisation can receive (half of it: the peak is twice the
largest file). «The machine, as the node reads it» opens on processor, cores,
memory (the container's beside the machine's), GPU, free space, and what it
could not read. «Run the voice test again» starts it in the background
(`POST /v1/admin/node-class/probe`) and the page follows it; it is greyed out
when no voice engine is declared.

No new menu item: a page was taken out on 28 December so as not to have two
where one is enough, and whoever asks how this machine is doing comes here.
**Resources** links to it (`#health`); a link to a panel inside a page now
opens that panel (`hashchange` in `console.js`). The endpoints, the card's
shape and the thresholds are in `docs/REST-API.md`, «What class of machine
this node runs on».

## Measuring it

```bash
python dev-stack/smoke_node_admin.py        # includes health: states, bound, 401/403
```

By hand, the measure that matters — a stopped service must not read `ok`:

```bash
docker-compose --env-file .env.dev -f dev-stack/docker-compose.dev.yml stop rustfs
# reload https://em.localhost:8443/em/home/ → Node Health → s3: unreachable
docker-compose --env-file .env.dev -f dev-stack/docker-compose.dev.yml start rustfs
```
