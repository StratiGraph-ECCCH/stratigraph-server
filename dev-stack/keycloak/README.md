# The dev realm

`realm-em-dev.json` is imported by the dev-stack Keycloak at start-up. Everything
in it is a **development** credential and none of it is ever a production one:
the real realm is the shared Keycloak the Ansible role points at.

**The file itself carries no comments on purpose.** Keycloak's importer
deserializes strictly and refuses an unknown key — a `_comment` field at the top
stops the container from starting, with a Jackson stack trace that says nothing
about realms. So the explanation lives here.

What it seeds, and why each piece is needed to get a token with `curl`:

| piece | why |
|---|---|
| realm `em-dev` | the isolated realm this stack validates against |
| client `em-server` | confidential (`em-dev-secret`), **service accounts ON** so `client_credentials` works, **direct access grants ON** so a password grant works too — which is what a human uses |
| mapper `audience` | **the one that is always missing.** Without it the token's `aud` is `account`, and StratiGraph Server answers `403 … issued for another client`. It is the single most common reason a correct-looking token is refused |
| mapper `audience-chatbot` on `em-server` | added 2026-10-12 so that **one `token.sh` token opens both doors** — the room and StratiField's `/chat/` — and a StratiField on the node can be proved without a browser login. Before it: `/chat/v1/room` → `403 the token's audience does not include 'em-chatbot'`, and the two browser clients that do carry `em-chatbot` (`em-console`, `em-tools`) are public with direct access grants OFF. No new trust: every token a browser gets here already names both audiences. **Dev only**, because the client it sits on is a password-grant client with a secret written in this file; the real realm has no such client |
| mapper `orcid` | puts the user's ORCID iD in the token, so the room stamps an identity (`_identity()` in `app/ws.py` reads `orcid` first) instead of leaving edits unsigned |
| user `dev` / `dev` | the human; carries the ORCID attribute. Bootstraps as the **owner** of any room they are the first to join |
| user `viewer` / `viewer` | a second, ordinary authenticated identity with **no** membership anywhere. Added 2026-08-17 for the embargo end-to-end (`dev-stack/smoke_embargo_viewer.py`): the gate refuses anybody below editor, and with one user in the realm there was nobody to be refused — the 403 could only be measured against a stand-in. Its ORCID is a different one, so a room can tell the two apart |

| users `editor` / `editor2` / `outsider` (password = username) | added 2026-10-25 for **firme vere e ruoli nella stanza**: the four cases a room tells apart need four people. `editor` and `editor2` are two editors (two authors to tell apart in one room's register), `viewer` above is the reader, and `outsider` is an authenticated identity with **no** role anywhere — the one the door closes on with 4403. ORCIDs `0000-0000-0000-0028`, `0000-0000-0000-0036`, `0000-0000-0000-0044` (valid check digits, not real people). The ROLES are not here: roles live in the room's ACL on StratiGraph Server (`PUT /v1/rooms/{id}/members/{orcid}`), the realm only says who somebody is |
| client `em-tools` | added 2026-10-04 for **EM Tools in Blender**: a NATIVE app, public, PKCE S256, standard flow only, and ONE redirect URI, `http://127.0.0.1/` — no port, no wildcard. Measured on this image (Keycloak 24.0.4, throwaway container): registered without a port, `http://127.0.0.1/` admits `http://127.0.0.1:<any port>/` (the loopback rule of RFC 8252 §7.3), the PATH stays exact (`/other` → «Invalid parameter: redirect_uri»), `http://localhost/*` behaves the same, `http://[::1]/*` does NOT admit `[::1]:<port>`, and a URI with a port admits that port only. Same mappers as `em-console`, so the node cannot tell the two tokens apart. The node names it in `/v1/auth-config` as `native_client_id` (`EM_NATIVE_CLIENT_ID`, `em-tools` on the dev stack); a realm without it leaves the field empty and Blender says so before opening a browser. Not on `em-console`: that client's returns are pages |
| client `stratifield-breve` | public, PKCE S256, **access tokens of 60 s**, same three mappers as `em-console` (`em-server` + `em-chatbot` audiences, `orcid`), redirect URIs of the field page only. Exists for the EXPIRY proofs: `em-console` issues 900 s, and a token that lapses inside an open session is a thing nobody waits a quarter of an hour to watch. Direct access grants ON, so a smoke can mint one with `curl` (dev realm only). Point a StratiField at it with `EM_STRATIFIELD_CLIENT_ID=stratifield-breve` |

No custom scope is required, so `OIDC_REQUIRED_SCOPE` stays unset.

**Lifespans, measured on 25 October**: `em-server` (password grant) 3600 s ·
`em-console` (the pages' PKCE client) 900 s · `stratifield-breve` 60 s. The
refresh token lives 1800 s (`refresh_expires_in`), the realm's SSO idle.

## `em-console`'s redirect URIs, and the two that are deliberately NOT there

pyarchinit-mini joined the realm on 2026-09-12 by REUSING `em-console` — the
public client the other browser pages already use — rather than by getting a
third client. It needs nothing `em-console` does not already have: the standard
flow and the `orcid` mapper. A client per page would be three places to add a
mapper to.

**And it needs the `orcid` mapper through `/userinfo`, not through the
id_token.** Worth writing down, because the first live sign-in failed on it and
the next reader will hit the same wall: both mappers on both clients carry

    id.token.claim       = false
    access.token.claim   = true
    userinfo.token.claim = true      (orcid only)

So an id_token from this realm carries **no `orcid`** and **no
`aud: em-server`** — and neither is a gap. An id_token's `aud` is the client
that requested it (OpenID Connect Core); `em-server` is the audience of the
ACCESS token, which is what a resource server validates and what the `audience`
mapper exists to write. A CLIENT reading its own id_token must check `aud`
against its own `client_id`, and must ask `/userinfo` for the ORCID.

The alternative — flipping `id.token.claim` to true here — was deliberately not
taken: it changes a file the whole stack imports, and on the institutional node
this realm belongs to somebody else. A door that only opens while a third party
keeps a flag set is a door that closes one day without warning.

Four spellings, and they arrived in two goes for a reason worth keeping:

    http://localhost:8090/*                    (2026-09-12)  ← WITHDRAWN 10-07
    http://127.0.0.1:8090/*                    (2026-09-12)  ← WITHDRAWN 10-07
    https://em.localhost:8443/pyarchinit/*     (2026-09-17)  ← WITHDRAWN 10-07
    https://localhost:8443/pyarchinit/*        (2026-09-17)  ← WITHDRAWN 10-07

On 12 September the last two were **considered and refused**, because
`Caddyfile.dev` had no `/pyarchinit/*` route: granting them would have made
Keycloak answer «accepted» for an address that could not be reached, which is
worse than a refusal because it looks like it works.

On 17 September the route was built, so the reason lapsed and they were added.

**And on 7 October 2026 all four were withdrawn**, because pyarchinit-mini left
the stack: the decision is that we will not use it (the DESKTOP pyarchinit is
another thing and stays). The reason of 12 September came back exactly as it was
written — a redirect granted towards a path that answers nothing is a surface
left open for an app that is not there — so the grants went with the route.

Two of the four do not contain the word «pyarchinit». `grep -rn pyarchinit` on
`dev-stack/` finds the last two and misses the first two: what names them is the
PORT, `PYARCHINIT_PORT:-8090`, which the compose no longer publishes. Worth
writing down, because that is how a grant survives the thing it was granted for.

## `em-console`'s redirect URIs · the catalogue, added 2026-10-07

    https://em.localhost:8443/catalog/ui/*     (2026-10-07)
    https://localhost:8443/catalog/ui/*        (2026-10-07)

The catalogue's page held no token until then, «and that is deliberate»: a
catalogue exists to be found, and an anonymous caller must be answered. Reading
stays anonymous. What changed is that `DELETE /catalog/study/{id}` — written,
tested and running from the start — was callable by nobody with a browser,
because the only surface that shows a study had no way to be anybody.

The SAME client (`em-console`) and the same reasoning as pyarchinit-mini's in
September: it needs nothing that client does not already have, and a client per
page would be four places to add a mapper to.

What made the route possible was not a Caddy line but the thing that Caddy line
needs on the other side: pyarchinit-mini serves at its own root, so
`handle_path` strips `/pyarchinit` and hands it back in `X-Forwarded-Prefix`,
and the application turns that into WSGI's `SCRIPT_NAME` with `ProxyFix` — but
**only when `PYARCHINIT_BEHIND_PROXY` is set**, which the compose does for that
one service. Without it those headers are caller-supplied, and most people who
run pyarchinit-mini expose it directly.

Changing any of this means changing **this file**, not only `.env.dev`: the env
file selects which realm/client to ask for, the JSON is what actually exists.

**And a change here needs a RE-IMPORT.** Keycloak runs `start-dev
--import-realm`, which imports only when the realm is not already in the
container's own database — so editing this file changes nothing until the
container is recreated:

    cd dev-stack && docker-compose -f docker-compose.dev.yml --env-file .env.dev \
        up -d --force-recreate keycloak

The re-import mints **new realm keys**: every token issued before it stops
verifying. That is expected, and it is why a room that suddenly answers 4401
right after a realm change is not a bug — ask for a token again.

## Resta collegato su questo computer — the long session (2027-01-01)

E.D., 1 January 2027: «mi sto deloggando su una macchina con un browser che sto
usando io». Measured on 24.0.4 before the change: the realm declared nothing
about sessions, so Keycloak's factory values held — 30 minutes idle
(`ssoSessionIdleTimeout` 1800), 10 hours at most (`ssoSessionMaxLifespan`
36000), «Remember me» off, and `KEYCLOAK_IDENTITY` a browser-session cookie:
closed the browser, gone.

What the realm file now says, and nothing else:

| key | value | why |
|---|---|---|
| `rememberMe` | `true` | the box on the sign-in page, **empty by default** |
| `ssoSessionIdleTimeoutRememberMe`, `ssoSessionMaxLifespanRememberMe` | `1209600` | ticked, the session lasts 14 days, browser closed or not (the cookie gets `Max-Age=1209600`) |
| `localizationTexts.{it,en}.rememberMe` | «Resta collegato su questo computer — spuntala solo su un computer tuo» / «Stay logged in on this computer — tick it only on a computer of your own» | Keycloak 24's page draws ONE escaped label for the box, so the line «tick it only on a computer of your own» lives inside it |

The normal session and every token lifespan are untouched: without the box,
everything is as before; with it, access tokens still last 900 s on
`em-console`, and the refresh token lives as long as the session (14 days
instead of 1800 s).

**ORCID.** Keycloak ignores the box on the external provider's road (measured:
the ORCID button is a link, the box never travels, the session is born short).
So the door shows the box **before** leaving for ORCID and, ticked, adds
`em_remember=1` to the request; Keycloak keeps extra request parameters as
client notes (`client_request_param_em_remember`), and a small **Java**
authenticator, `providers/em-remember.jar` (id `em-remember`, sources in
`providers/em-remember/`), run by the flow `em remember after orcid` that the
ORCID provider runs after every sign-in (`postBrokerLoginFlowAlias`), sets the
note the password form would have set. Keycloak loads it from
`/opt/keycloak/providers/` like any provider: **no preview feature** is needed
(the first version, 1 Jan 2027, was JavaScript and needed `--features=scripts`;
it is gone). The compose file mounts the jar. At start Keycloak logs
`KC-SERVICES0047: em-remember … is implementing the internal SPI
authenticator`: every home-made authenticator gets that warning, and it means
the jar is tied to the Keycloak version it was compiled against (24.0.4).

**How the jar is made.** `providers/build_em_remember.py` compiles the two
classes in Docker, with nothing installed on the machine: `javac --release 17`
from `eclipse-temurin:17.0.11_9-jdk`, pinned by digest (the same Java 17.0.11
that runs inside Keycloak 24.0.4), against the Keycloak jars copied out of
`quay.io/keycloak/keycloak:24.0.4` itself, so no Maven and no dependency from
elsewhere. It packs the archive with fixed dates and a fixed order, and writes
inside it the SHA-256 of every source: two builds give the same jar byte for
byte, and anybody can check the binary in this public repository against its
sources.

```bash
python3 dev-stack/keycloak/providers/build_em_remember.py           # compile, rewrite the jar
python3 dev-stack/keycloak/providers/build_em_remember.py --verify  # compile, compare byte for byte
python3 dev-stack/keycloak/providers/build_em_remember.py --check   # no Java: the sources' digests
```

When Keycloak moves past 24.0.4, change `KC_IMAGE` and `KC_JARS` in the
builder to the new version, rebuild, and run the smoke below.

**Why that flow is NOT in this file.** Measured: a realm imported with that flow
and without the jar imports cleanly and then **breaks every ORCID sign-in**
(`IDENTITY_PROVIDER_POST_LOGIN_ERROR`). So the flow is attached by the
repeatable step below, and only where Keycloak has loaded the authenticator; if
one day it is attached and the authenticator is gone, the same step detaches it.

**Signing out** ends the long session on that browser (the realm expires the
cookies). **A new password** set by the node and **a person removed** end ALL
the person's sessions, long ones included: `reset-password` alone leaves them
open (measured), so the server calls `POST /users/{id}/logout` after it
(`app/keycloak_admin.py`, `end_sessions`).

### The repeatable step, for a realm that already exists

A realm is imported once. `python -m app.stay_logged_in` brings the setting to
an existing realm through the admin API — realm keys, the two labels, the flow
and the ORCID provider's post-login flow — and never touches people, passwords
or sessions. Without `--apply` it only looks and says what it would change.
It uses the server's own Keycloak credentials (`EM_KC_ADMIN_*`); they must be
allowed to change the realm (`manage-realm`), not only users.

**The Mac's dev node** (the server container mounts `app/`):

```bash
# 1 · the box for passwords, now, without restarting anything
docker exec -w /srv/em-server em-dev-server python -m app.stay_logged_in --apply
# 2 · the box through ORCID: Keycloak recreated with the jar mounted (no
#     preview feature). This Keycloak has no data volume: recreating it
#     re-imports the realm (people made in the console are lost, see below).
#     When you decide to:
cd dev-stack && docker compose --env-file .env.dev -f docker-compose.dev.yml \
  up -d --force-recreate --no-build keycloak
docker exec -w /srv/em-server em-dev-server python -m app.stay_logged_in --apply
```

That plain `up` mounts the committed realm and the `em.localhost` address. If
the stack was started as `./fcn-up.sh <HOST>` (the Mac on 1 Jan 2027 was
`192.168.1.214`: `docker inspect em-dev-keycloak` shows which realm file is
mounted), render that realm again and pass the same two values, or Keycloak
comes back with the wrong address. Measured with `docker-compose config`: this
gives the running container's command, address and realm, plus the jar.

```bash
cd dev-stack
python3 render_realm.py --host 192.168.1.214 --porta 8443 \
  --out keycloak/realm-em-dev.192.168.1.214.json
REALM_FILE=./keycloak/realm-em-dev.192.168.1.214.json \
OIDC_PUBLIC_ORIGIN=https://192.168.1.214:8443 \
  docker-compose --env-file .env.dev -f docker-compose.dev.yml \
  up -d --force-recreate --no-deps --no-build keycloak
docker exec -w /srv/em-server em-dev-server python -m app.stay_logged_in --apply
```

(`docker-compose`, the Homebrew binary: on this Mac `docker compose` is not
installed, see `platform.sh`.)

**A field node** (`fcn-up.sh`, Keycloak data on the `keycloak_field_data`
volume, so people and passwords survive a recreate): after `git pull`,

```bash
./fcn-up.sh                                   # recreates Keycloak with the jar mounted
docker exec -w /srv/em-server em-dev-server python -m app.stay_logged_in --apply
```

**The CNR node** (its Keycloak is run by the house; instructions only):

1. add `em-remember.jar` to `/opt/keycloak/providers/` and restart Keycloak
   (on an optimized image, run `kc.sh build` once more first, as for any
   provider). **No preview feature** is needed. The jar is compiled against
   Keycloak 24.0.4: on another version, rebuild it (see «How the jar is made»).
   Without this step the box works for passwords only, and that is safe;
2. run the step with an account allowed to manage the realm:
   `EM_KC_ADMIN_URL=https://…/auth EM_KC_REALM=<realm> EM_KC_ADMIN_USER=… EM_KC_ADMIN_PASSWORD=… python -m app.stay_logged_in --apply`;
3. or by hand in the admin console: *Realm settings → Sessions*: «SSO Session
   Idle Remember Me» and «SSO Session Max Remember Me» 14 days; *Login*:
   «Remember me» on; *Localization → Realm overrides*: `rememberMe` in `it` and
   `en` with the two labels above; *Authentication*: a new flow `em remember
   after orcid` with the step «EM remember after ORCID» set to *Required*;
   *Identity providers → orcid*: «Post login flow» = `em remember after orcid`.

What the node then declares: `GET /v1/node` → `sign_in.remember_days: 14`,
`sign_in.remember_orcid: true`. The proof on a throwaway Keycloak, with a real
Chrome closed and reopened: `dev-stack/smoke_resta_collegato.py`.

## Re-importing the realm after you change it — no `--wipe` needed

MEASURED 2026-08-29, because "import happens once" had become folklore here and
the folklore was costing a `--wipe` (which erases the studies, the rooms and the
bucket) every time somebody added a redirect URI.

This Keycloak has **no data volume**: the service mounts only
`realm-em-dev.json`, read-only, and `start-dev` keeps its database inside the
container. So the realm is re-imported whenever the CONTAINER is recreated:

```bash
docker compose --env-file .env.dev -f docker-compose.dev.yml \
  up -d --force-recreate --no-build keycloak
```

Healthy in ~30s, and the new realm is live. `--wipe` is for when you want the
DATA gone, which is a different intention and should stay a different command.

The trade-off, stated: nothing you do in the admin console survives a recreate
either. Edit the JSON, not the running realm — the JSON is the one that is in
git.

## `/auth`, and why Keycloak has ONE public URL

Keycloak serves under `KC_HTTP_RELATIVE_PATH=/auth` so Caddy's `handle /auth/*`
lands (with `handle`, the prefix is KEPT, so Keycloak must expect it — with
`handle_path` it is stripped and Keycloak must not). And `KC_HOSTNAME_URL` fixes
the FRONTEND url, which is what decides the `iss` a token carries.

That last part is the fix to a real bug, not tidiness. `app/auth.py` verifies
`iss` strictly against `OIDC_ISSUER`; with two spellings of the realm (the proxy
on 8443 and the direct port on 8085) tokens from one door are refused by a
service configured for the other. One frontend URL means one `iss`, whichever
door it came through — measured: a token from `token.sh` (direct port) carries
`iss = https://em.localhost:8443/auth/realms/em-dev` and `GET /v1/whoami` answers
200.

## L'accesso sul campo — ORCID, the accredited list, the node's password (2026-10-01)

Decided by E.D. on 1 October 2026: **a user is an ORCID**. Online you sign in
with ORCID (*verified by ORCID*); on the field, without internet, with the iD and
a password the node gave you (*attested by the node*). Nobody gets a password who
has not signed in once with real ORCID. What the realm carries for it, every piece
measured on this image (Keycloak 24.0.4) in a throwaway container:

| piece | what it does |
|---|---|
| `identityProviders[orcid]` | OIDC broker towards `${ORCID_ISSUER}` (sandbox by default, `https://orcid.org` for the real one). Endpoints written out, not discovered: Keycloak's importer does no discovery. **Client id and secret are `${ORCID_CLIENT_ID}` / `${ORCID_CLIENT_SECRET}`**: Keycloak resolves the placeholders from its own environment at import (measured: the id came out substituted), and the compose passes them from `.env.dev` or the shell. Never in this file |
| `identityProviderMappers` | username = the ORCID `sub` (the iD); attribute `orcid` = the `sub`, FORCE-synced at every login |
| flow `em accredited first login` | the IdP's first-login flow: **detect existing user** + **automatically link**. No «create user»: an iD with no user is refused — measured: «The ORCID iD 0000-0003-5555-5559 is not accredited on this node…» (the realm overrides `federatedIdentityUnavailableMessage`). Keycloak has no condition «iD in a list», so the list is enforced by **who exists**: `../accredit.sh` creates the users from `../accredited.yaml` |
| user profile | KC 24 has the declarative user profile ON, and **an undeclared attribute is silently dropped by the admin API** (measured: a user created with `orcid` came back without it). So `orcid` is declared (pattern-validated, edit = admin only), and email/first/last name are no longer required — otherwise every login of a user without an e-mail would stop at «update your profile» |
| mappers `em-idp`, `em-auth-reported` | on every client that carries `orcid`. `em_idp` = the user-session note `identity_provider` (`orcid` after a brokered login, absent after a password); `em_auth_reported: true` says this realm reports the mode, so absence means *password*. `oidc-amr-mapper` exists in 24.0.4 but gave `amr: []` for both — not used. `/v1/whoami` reads them (`app/identity.py::auth_mode_of`) |

The offline password: `../offline-password.sh <iD>` — for a user LINKED to
`orcid` here, **or** attested by a trusted institutional node (read from the
register of people: `EM_PEOPLE_DIR`, or inside the server's container), **or**
added knowingly without a network (marked not verified); chosen by the person at
the prompt, temporary (changed at first use). The same rule as the API
(E.D., 26 Dec 2026).

Two files, NOT `realm-em-dev.demo.json`: that one is rendered by
`render_realm.py` and git-ignored (`realm-em-dev.*.json`), so it follows this
file at the next `fcn-up.sh`.

## EMStudio desktop signs in here too — `org.extendedmatrix.emstudio:/oidc-return` (2026-10-03)

The desktop app's page is served by its shell (`tauri://localhost` on macOS and
Linux, `http://tauri.localhost` on Windows), and `em-console` accepted only
http(s) addresses: «Sign in to StratiGraph» from the desktop stopped at
Keycloak with «Invalid parameter: redirect_uri» (2 October). Two things were
added to `em-console`, and each was measured on a throwaway Keycloak 24.0.4
before it went in:

    redirectUris  + org.extendedmatrix.emstudio:/oidc-return
    webOrigins    + tauri://localhost
                  + http://tauri.localhost

- **The redirect is a private-use scheme** (RFC 8252 §7.1), the reverse-DNS of
  the app's identifier. Keycloak accepts it, EXACTLY: `…:/oidc-return` → the
  login page (200), `…:/other` → 400 «Invalid parameter: redirect_uri». After
  the password it answers `302 Location: org.extendedmatrix.emstudio:/oidc-return
  ?state=…&session_state=…&iss=…&code=…`; the system browser hands that to the
  OS, the OS to the app. PKCE S256 as for every page.
- **The two origins are for the code exchange**, which the webview makes with
  `fetch`: from `Origin: tauri://localhost` the token endpoint answers 200 with
  `Access-Control-Allow-Origin: tauri://localhost` (and the preflight too).
  `+` alone derives the origins from the http(s) redirects, and the webview is
  none of them.
- **Not through the public page** (`https://extendedmatrix.org/orcid/callback/`,
  the one ORCID's own sign-in returns to): the node's password is THE way in
  without internet, and a return through a page on the internet would close it
  exactly where it is needed. The node sends the browser straight to the app.

**On a real node**, the realm's owner adds the same three lines to the public
client the node names in `/v1/auth-config` (`EM_CONSOLE_CLIENT_ID`, default
`em-console`). Nothing else: no secret (the app is a public client), no new
client, no mapper.

## Il nodo di sviluppo che parla con ORCID (2026-10-03)

The provider is in the realm since 1 October (`identityProviders[orcid]`, above);
what it lacks is an ORCID client. Until it has one, `/v1/auth-config` says so —
`orcid_idp_ready: false` and `orcid_idp_why` (`app/orcid_idp_probe.py` starts the
round trip a browser starts and reads the `client_id` Keycloak is about to send
to ORCID; measured on em-dev: `orcid-client-not-registered`) — and EMStudio's
«Who you are» shows the node's ORCID way closed, with that reason, instead of
sending the person to ORCID to be told «invalid client».

The steps are E.D.'s (the secret is E.D.'s, and nobody else writes it):

1. **On orcid.org › Developer Tools**, in the application `APP-DBYSPGP676HKN8OE`
   (the one EMStudio uses for ORCID's own sign-in), add the broker's redirect
   URI — measured on this Keycloak 24.0.4, it is the `redirect_uri` Keycloak
   sends to ORCID:

       https://em.localhost:8443/auth/realms/em-dev/broker/orcid/endpoint

   (one per node: `https://<node>/auth/realms/<realm>/broker/<alias>/endpoint`).
2. **In `dev-stack/.env.dev`** (git-ignored; the model is in `.env.dev.example`):

       ORCID_CLIENT_ID=APP-DBYSPGP676HKN8OE
       ORCID_CLIENT_SECRET=<the secret ORCID shows once>
       ORCID_ISSUER=https://orcid.org

   The secret stays in Keycloak: it is the BROKER that exchanges ORCID's code
   (`client_secret_post`, the only method ORCID's token endpoint offers). It
   never reaches EMStudio, which signs in to the node with PKCE and no secret.
3. **Recreate Keycloak with the env file** — the placeholders are resolved at
   import, and the import runs only on a fresh container:

       cd stratigraph-server/dev-stack
       docker-compose --env-file .env.dev -f docker-compose.dev.yml up -d --force-recreate --no-build keycloak

   (`docker compose …` where the plugin exists.) The re-import also brings in
   the desktop redirect above, and mints new realm keys: sign in again.
4. **Check**: `curl -sk https://em.localhost:8443/em/v1/auth-config` says
   `"orcid_idp_ready": true` (after a minute: the answer is cached 60 s, and
   the server reads it through `http://keycloak:8080`). Then in EMStudio, «Who
   you are» › «Sign in to StratiGraph with ORCID».

A user still has to EXIST to come in through ORCID (`em accredited first
login`, above): `../accredit.sh` creates them from `../accredited.yaml`.
