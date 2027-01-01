# The node's own API: people, a key, a trash, and trust

*StratiGraph Server · written for whoever builds a client for the node console,
or scripts what the console does. Every request and response on this page was
run against the dev stack on 18 November 2026, between 20:34 and 20:37 UTC, in
two rooms made for it (`admin-2026-11-18` and `scavo-orfano-2026-11-18`) and
with two test people (`0000-0000-0000-0415`, `0000-0000-0000-0423`). Nothing is
written by hand except the abridgements, which say so, and the indentation of
the JSON. For the clickable reference, open `/docs` on any node and look under
the tag **node**.*

## Who may knock on this door

The node console (`/em/home/` on the dev stack) is a web page; everything it shows and
everything it changes goes through the routes on this page. They all live under
`/v1/admin/`, and **every one of them but one wants the operator capability**: the
realm role `em-operator`, an ORCID iD in `EM_OPERATORS`
(`docs/USER-MANAGEMENT.md`; on OpenShift, `deploy/openshift/README.md`), or the
profile `super` in the node's register of people, which only another operator
can give (see below). Owning a room does not give it, and nobody can grant it
to themselves.

Below, `$TOKEN` is a token of the dev stack's `dev` user, an operator through
`EM_OPERATORS`; `$VIEWER` is a token of `viewer`, an ordinary person. Both come
from `dev-stack/token.sh`. `$NODE` is `https://em.localhost:8443/em`.

**The one question that never refuses.** Before it draws anything, the console
asks whether you are an operator. That question answers `200` for everybody,
because a page that says *«you are not an operator, and this is how one
becomes one»* teaches more than a page that shows an error:

```bash
curl -s -H "Authorization: Bearer $VIEWER" $NODE/v1/admin/whoami
```

```json
{"operator": false, "orcid": "0000-0001-5109-3700",
 "capability": "realm role «em-operator» or 1 allow-listed ORCID(s)", "auth": "keycloak"}
```

**Every other route refuses, and says why.** Without a token it is a `401`;
with a token that is not an operator's it is a `403`, always with the same
sentence — this is what a client should show, rather than retrying:

```bash
curl -s -H "Authorization: Bearer $VIEWER" $NODE/v1/admin/people
```

```json
{"detail": "this is the node's console, and it needs the OPERATOR capability — the realm role «em-operator», or an entry in EM_OPERATORS. Owning a room does not grant it (and no endpoint here can): ask whoever runs this node. Per-room management lives in the room's own API."}
```

The token in that last request belonged, on the night of the test, to a person
who had just created a room and owned it: same `403`.

## Who manages this node, and whose child it is

(1 Jan 2027, MICRO-angolo-1.) The public card (`GET /v1/node`) carries
`managed_by` and `parent`. `managed_by` is a line the manager writes, a person
or an office: it is empty until somebody writes it, and the node never fills it
from the operators of its register, because anybody reads the card. The door of
a node shows it to whoever asks for access. `parent` is the name of the
institutional node that twinned this one, from the accepted twinning; empty
without a twinning or after the end of its campaign.

```bash
curl -s -H "Authorization: Bearer $TOKEN" -X PUT $NODE/v1/admin/node-card \
  -H 'Content-Type: application/json' -d '{"managed_by": "Ufficio scavi CNR-ISPC"}'
```

```json
{"managed_by": {"text": "Ufficio scavi CNR-ISPC", "set_by": "0000-0002-1825-0097",
  "set_at": "2027-01-01T15:00:00Z"}, "managed_by_max": 160,
 "parent": "CNR-ISPC", "parents": ["CNR-ISPC"], "public": true}
```

One line: new lines and repeated spaces become one space; more than 160
characters is a `422` and nothing is written; an empty line takes it off the
card. Every change goes in the node's event log (`node.managed_by_set`, with
`before` and `after`). `parents` lists every living twinning, most recent
first; the card carries the first. In the console: Node Health, «The node's
card», with the sentence that the card is public.

## A person's own account, and their picture

(1 Jan 2027, MICRO-angolo-4, `app/my_account.py`.) Every person the register
knows reads and changes their own account (`/v1/me/profile`, `/v1/me/picture`,
`/v1/me/password`, `docs/REST-API.md`): language and picture are theirs, the
name follows where it came from (the one you wrote in People stays yours to
change), and where the node gives passwords of its own they change their
password themselves, with the current one, the node's minimum and the same
wait as the entrance by name. A changed password closes every session of the
person, as yours does (`POST /v1/admin/people/{orcid}/password`).

The manager **takes a picture away** — an unsuitable one, or on request — and
never puts one:

```bash
curl -s -H "Authorization: Bearer $TOKEN" -X DELETE $NODE/v1/admin/people/0000-0001-0000-4001/picture
```

```json
{"orcid": "0000-0001-0000-4001", "removed": true}
```

A person taken off the node (`DELETE /v1/admin/people/{orcid}`) loses the
picture too. Pictures live beside the register, one file per person
(`pictures/<iD>.jpg`, 256 px JPEG re-encoded without metadata), readable by the
node's process only; the register keeps `lang`, `lang_at`, `picture_at` and
`picture_sha`. The log (`GET /v1/admin/log`): `person.lang_set`,
`person.picture_set`, `person.picture_removed` (by the person or by you),
`person.password_changed` — never a password, never the picture.

**The name from ORCID arrives as a proposal** (1 Jan 2027, E.D. 18:11,
`app/travelling.py` §5). When the institutional node knows a person by a
different name written by ORCID, the field receives it **beside** the name in
use, never in its place: on a field node the surname is the key of the log-in
by name, and a name that changed by itself would change the door. `GET
/v1/admin/people` shows, per person, `name_proposal`:

```json
{"name": "Carla Bianchi", "current": "Carla Rossi", "source": "orcid",
 "from": "central.example", "at": "…", "arrived_at": "…", "waiting": true,
 "door": {"name": "Carla Bianchi", "new_words": ["Bianchi"], "lost_words": ["Rossi"],
          "it": "Se accetti, da quel momento questa persona entra con il nome «Carla Bianchi»: …",
          "en": "If you accept, from then on this person logs in with the name «Carla Bianchi»: …"},
 "same_name": {"reason": "same_name", "people": [{"orcid": "…", "name": "Mario Bianchi"}],
               "it": "…", "en": "…"}}
```

`door` is computed with the rule of the entrance itself (every word written
must be, whole, in the name; no case, no accents), so the words it names are
the words that will open the door and the ones that stop: read them **before**
you accept. `same_name` (the code of the log-in by name) is there when the new
words are in the name of another person of the node: at the door the two are
told apart by their password, and the node asks for first name and surname if
the password is the same. The gesture:

```bash
curl -s -X POST -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"decision": "accept", "name": "Carla Bianchi"}' \
  "$EM/v1/admin/people/0000-0002-9079-593X/name-proposal"
```

`name` is the proposed name **as you read it**, and must be the one waiting (409
`name_not_as_proposed` otherwise: the proposal changed while you were reading);
with a namesake, accepting needs `"same_name": true` too (409 `same_name`
otherwise, with `people` and `door`). Accepted, the name is ORCID's (`name_from:
orcid`, no third source) and Keycloak's display name follows; from that moment
the person logs in with the new words, and whoever is already in stays in (the
token and its renewal belong to the iD). `{"decision": "leave"}` keeps the name
and remembers the one left (`name_left: {name, at, by}` on the person): the
same proposal does not come back at any round, only a different name does. No
proposal waiting: 404 `no_proposal`. Writing the proposed name by hand in
People closes the proposal too. In the console: People → the person → Profile,
with the door sentence, the namesakes and a tick «I have read it». The log:
`person.name_proposed`, `person.name_proposal_accepted`,
`person.name_proposal_left`.

**The picture and the language travel** (1 Jan 2027, MICRO-angolo-5,
`app/travelling.py`): with the package and at every reconciliation and
synchronisation round (below, «A package of people» and «Verified, not
verified, reconciled»). Whoever changed last *by the person* wins, with the
date and the node of origin (`lang_from`, `picture_from`). **When you take a
picture away, it stays away on your node** — a picture from the other node that
is older than your gesture does not come back over it — but your gesture does
not travel: on the other node nobody asked to take it away. A picture the
person puts after your gesture counts again, here and there. The register adds
`lang_from`, `picture_from`, `picture_by` (`manager` after your gesture), the
`*_boot` of the machine, and `picture_wait_*` while a picture's bytes are on
their way. The log: `person.lang_arrived`, `person.picture_arrived`,
`person.picture_removed` with `by: node:<peer>` and `origin`, and `clock:
not_known` when the hour of a change could not be known.

## Access requests

(1 Jan 2027, MICRO-angolo-3.) On an institutional node, whoever signs in with
ORCID and is missing from the register may leave one request (`POST
/v1/access-request`, `docs/REST-API.md`). The manager switches the door on,
reads the requests in People, at the top, and answers each one: **accept**,
choosing the profile, or **close**, with an optional line the person reads.
Rooms stay a separate decision: an accepted person is in the register, with no
room, until an owner gives them a role.

```bash
curl -s -H "Authorization: Bearer $TOKEN" -X PUT $NODE/v1/admin/access-requests \
  -H 'Content-Type: application/json' -d '{"on": true}'
curl -s -H "Authorization: Bearer $TOKEN" $NODE/v1/admin/access-requests
curl -s -H "Authorization: Bearer $TOKEN" -X POST \
  $NODE/v1/admin/access-requests/0000-0001-5109-3700/accept \
  -H 'Content-Type: application/json' -d '{"profile": "user"}'
curl -s -H "Authorization: Bearer $TOKEN" -X POST \
  $NODE/v1/admin/access-requests/0000-0001-5109-3700/close \
  -H 'Content-Type: application/json' -d '{"note": "Write to me from your institute address"}'
```

```json
{"on": true, "set_by": "0000-0002-1825-0097", "set_at": "2027-01-01T16:00:00Z",
 "institutional": true, "receives": true, "waiting": 1, "open_max": 50,
 "keep_days": {"pending": 90, "done": 30}, "privacy": {"it": "…", "en": "…"},
 "requests": [{"orcid": "0000-0001-5109-3700", "name": "Irene Rilievo",
   "text": "Irene, survey of trench 3 with Anna.", "asked_at": "2027-01-01T16:00:00Z",
   "state": "pending", "delete_after": "2027-04-01T16:00:00Z"}]}
```

- **The switch** is off by default: a node collects personal data when its
  manager has decided to. Only an institutional node receives requests; on any
  other kind the switch is kept and the card stays `{"on": false}` (`receives`
  says what the card says). Recorded as `access_requests.switched`.
- **Accept** is the same act as adding the person in People (`PUT
  /v1/admin/people/{orcid}`: the same checks, the Keycloak account created or
  brought up to date), with the profile chosen here (`user`, `creator`, `super`;
  required) and the name ORCID gave. The entry the ORCID sign-in had made stops
  being «only a sign-in» (`added_at_sign_in` goes), so `/v1/whoami` says
  `enrolled: true`. The answer carries `person` and the list.
- **Close** takes an optional line, at most 200 characters, which the person
  reads beside «Your request is closed». The line is deleted with the request;
  the log keeps only the outcome.
- Both answer `404 no_request` and `409 not_waiting` with `reason`, `it`, `en`.
- **Keeping**: waiting, 90 days; accepted, closed or withdrawn, 30 days after
  the outcome. Every read and every write deletes what is due and logs
  `access_request.deleted` (iD, state, days kept). The file is
  `access-requests.json` beside the register, readable by the node's process
  only.
- **The log** (`GET /v1/admin/log`): `access_request.asked`, `.accepted` (with
  the profile), `.closed`, `.withdrawn`, `.deleted`, never the text or the line.

In the console: People, «Access requests · n» at the top on an institutional
node, with the switch, the requests waiting (name, iD, date, text, the day it
will be deleted, «Accept» with the profile, «Close»), the recent outcomes, and
the sentence on who reads them and for how long.

## What kind of node am I

`GET /v1/admin/node-kind` says what the node was declared to be
(`EM_NODE_KIND`) and what that kind of node still lacks. The checks are advice,
in Italian and English, at three levels (`bad`, `warn`, `info`); the two rules
behind them are both about an institutional node: it refuses test people, and
it gives no field passwords — except to the people marked as **trial users**
(E.D., 1 Jan 2027; see «Trial users» below). The first check, on every kind of
node, is `trial-users` when the register has any (`bad` on an institutional
node, `warn` elsewhere); `trial-var-retired` says that `EM_NODE_TRIAL` is still
set and does nothing.

```bash
curl -s -H "Authorization: Bearer $TOKEN" $NODE/v1/admin/node-kind
```

```json
{
  "kind": "field",
  "declared": true,
  "word_it": "nodo da campo",
  "word_en": "field node",
  "checks": [
    {"level": "info", "code": "test-people-on",
     "it": "Le persone di prova sono accese: va bene per le prove, spegnile prima di andare sul campo.",
     "en": "Test people are on: fine for trials, turn them off before going to the field."},
    {"level": "warn", "code": "trusts-nobody",
     "it": "Il nodo da campo non ha ancora nessun nodo di fiducia: aggiungi la chiave del nodo istituzionale (Trasferimenti) prima di partire, finché c'è rete.",
     "en": "The field node trusts no node yet: add the institutional node's key (Transfers) before leaving, while there is a network."}
  ]
}
```

## A node has people

A node knows a person by their **ORCID iD**, and by a profile: `super` (looks
after the node), `creator` (may create rooms), `user`. The list is
`GET /v1/admin/people` — the register, the accredited list, the operators the
deployment names, and everybody who holds a role in a room or a group, each
with where their profile comes from. `?keycloak=true` adds, for each person,
what the identity service knows of them (one more call each).

**Adding someone is putting them by iD.** `PUT /v1/admin/people/{orcid}` adds a
person, or changes their name or profile; a person put without a profile is a
`user`. The answer says what happened in Keycloak too:

```bash
curl -s -X PUT -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"name": "Prova Quarantuno"}' $NODE/v1/admin/people/0000-0000-0000-0415
```

```json
{
  "orcid": "0000-0000-0000-0415",
  "name": "Prova Quarantuno",
  "profile": "user",
  "profile_source": "register",
  "test": true,
  "registered": true,
  "listed": false,
  "rooms": 0,
  "rooms_owned": [],
  "groups": [],
  "added_by": "0000-0002-1825-0097",
  "added_at": "2026-11-18T20:35:21+00:00",
  "keycloak": {"exists": true, "enabled": true, "orcid_linked": false, "password": false},
  "notes": ["account created in Keycloak"]
}
```

The same request again with `"profile": "creator"` changes the profile and
answers with the same shape (`"notes": ["Keycloak account up to date"]`).

What it refuses, each with its sentence: an iD whose check digit is wrong; a
test iD (`0000-0000-…`, the range ORCID never issues) on a node that does not
allow test people; the last super-administrator demoted (`409`); a profile the
deployment fixes, through `EM_OPERATORS` or a realm role (`409`); and a change
to **your own** profile:

```bash
curl -s -X PUT -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"profile": "user"}' $NODE/v1/admin/people/0000-0002-1825-0097
```

```json
{"detail": "your own profile is changed by another super-administrator: the capability to look after a node is never self-granted"}
```

**A password for the field.** `POST /v1/admin/people/{orcid}/password` gives a
person the password they sign in with when there is no network, and the node
attests who they are. Only for an iD that ORCID verified once on this node — or
that a trusted node says ORCID verified (see below) — or a test person on a node
that allows them. The password is temporary unless `"temporary": false`, never
logged and never returned:

```bash
curl -s -X POST -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"password": "trincea-nord-41", "temporary": true}' \
  $NODE/v1/admin/people/0000-0000-0000-0415/password
```

```json
{"orcid": "0000-0000-0000-0415", "password": "set", "temporary": true}
```

**The rule** (E.D., 26 Dec 2026, `app/people.py::password_way`, shared with
`dev-stack/offline-password.sh`): a password is given when ORCID verified the iD
**here** (the account is linked to ORCID, or this node saw an ORCID sign-in), **or**
a node on the trust list **attests** it (read from the register, never from
Keycloak — the way a field node has, since it never talks to ORCID), **or** the
manager added the person knowingly without a network (`"unverified": true`,
below): discouraged, never forbidden, and the answer says so with
`"way": "declared"`, `"verification": "unverified"` and the sentence. The answer
names the way: `"way": "orcid" | "attested" | "declared" | "test"`.

A password shorter than eight characters is a `400`
(`"a password of at least 8 characters"`); a person with no account on the
node is a `404`; when no way holds the answer is a `409` whose sentence says
what is missing and how to get it — not in the register (import the
institutional node's package), attested by a node no longer trusted (put its key
back), or «to verify» (sign in with ORCID at the institutional node, then
reconcile) — and on a field node it says that the ORCID way is closed there;
when the server cannot reach Keycloak's admin API the answer is `503` and
names `dev-stack/offline-password.sh`; and an error from Keycloak itself is a
`502`. On a node declared `institutional` none of this is reached: the route
answers `409`, because an institutional node gives no field passwords — its
people sign in with ORCID, and the field password belongs to the field node.
The `409` names the way out for a node that only stands in for an
institutional one: mark the people who test it as trial users
(`POST /v1/admin/people/{orcid}/trial`, below) — the door opens for them only.

**Taking someone off.** `DELETE /v1/admin/people/{orcid}` takes the person out
of the register, of every room where they hold a role of their own, of every
group, and **disables** their Keycloak account (it does not delete it: what
they signed stays signed by their iD). Rooms they *own* are not touched — they
are listed, because such a room now needs a new owner. Here a test person who
had created a room on their own is taken off:

```bash
curl -s -X DELETE -H "Authorization: Bearer $TOKEN" \
  $NODE/v1/admin/people/0000-0000-0000-0423
```

```json
{"orcid": "0000-0000-0000-0423", "removed": true, "rooms_left": [],
 "rooms_owned": ["scavo-orfano-2026-11-18"], "groups_left": [],
 "keycloak": "account disabled", "still_listed": false}
```

You cannot take yourself off, nor an operator the deployment names, nor the
last super-administrator.

## The one time the node steps into a room

Inside a room, the node's operator counts only for the role they hold there.
There is one exception: a room left with **nobody who can manage it** — its
owner is no longer on the node, and no administrator of the room is.
`PUT /v1/admin/rooms/{room_id}/owner` hands such a room to a new owner, and
the act goes to the node's log. On the room the person above left behind:

```bash
curl -s -X PUT -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"orcid": "0000-0002-1825-0097"}' \
  $NODE/v1/admin/rooms/scavo-orfano-2026-11-18/owner
```

```json
{"room": "scavo-orfano-2026-11-18", "owner": "0000-0002-1825-0097",
 "members": [], "groups": [], "your_role": "owner"}
```

On a room that still has somebody who can manage it, the node does not step in:

```json
{"detail": "this room still has somebody who can manage it (0000-0002-1825-0097): they hand it over from the room. The node steps in only when nobody can."}
```

## What the console did, and who did it

`GET /v1/admin/log?limit=N` (1 to 1000, default 100) is the node's log, oldest
first: people added, changed and taken off, passwords set (never the
password), trust given and withdrawn, packages exported and imported, rooms
rescued, and what the list of accredited people changed when the node started
(`accredited-list`). The last two lines after the rescue above:

```json
[
  {"at": "2026-11-18T20:36:05+00:00", "kind": "person.remove", "by": "0000-0002-1825-0097",
   "orcid": "0000-0000-0000-0423", "rooms": [], "groups": []},
  {"at": "2026-11-18T20:36:05+00:00", "kind": "room.rescue", "by": "0000-0002-1825-0097",
   "room": "scavo-orfano-2026-11-18", "previous": "0000-0000-0000-0423",
   "owner": "0000-0002-1825-0097"}
]
```

## A node has a key, and trusts other nodes by name

People move between nodes — a field node goes out with the people of a dig, and
comes back. They travel as a **signed package**, and a node accepts a package
only from a node on its **trust list**: an explicit list of names, each with an
Ed25519 public key. Nothing is trusted by default; nothing is trusted by being
reachable.

**This node's key**, to give to the other node's operator:

```bash
curl -s -H "Authorization: Bearer $TOKEN" $NODE/v1/admin/node-key
```

```json
{"node": "em.localhost:8443", "public_key": "lU4HJvVretoyFHAM6bYN0c/+PLzH59bts91sTtAup6Q=",
 "fingerprint": "26:47:b4:5f:c3:49:7e:96:fc:08:4a:04"}
```

The fingerprint is there to be read aloud on the phone: the two operators
compare twelve bytes, not forty-four characters.

**Trusting a node** is `PUT /v1/admin/trusted-nodes/{name}` with its key; the
name must be the one its packages say they come from (`from`). **The list** is
`GET /v1/admin/trusted-nodes`, **forgetting one** is
`DELETE /v1/admin/trusted-nodes/{name}`. The dev stack has one node, so on the
night of the test it was told to trust *itself*, under its own name — the only
way to run a whole round trip on one machine; between two real nodes the key
comes from the other one.

```bash
curl -s -X PUT -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"public_key": "lU4HJvVretoyFHAM6bYN0c/+PLzH59bts91sTtAup6Q="}' \
  "$NODE/v1/admin/trusted-nodes/em.localhost:8443"
```

```json
{"public_key": "lU4HJvVretoyFHAM6bYN0c/+PLzH59bts91sTtAup6Q=",
 "fingerprint": "26:47:b4:5f:c3:49:7e:96:fc:08:4a:04",
 "added_by": "0000-0002-1825-0097", "added_at": "2026-11-18T20:35:38+00:00"}
```

`GET /v1/admin/trusted-nodes` then answers with an object keyed by name, each
entry the same four fields. A key that is not one is a `400`
(`"not an Ed25519 public key (base64, 32 bytes)"`). Forgetting answers
`{"node": "em.localhost:8443", "removed": true}`, and `"removed": false` the
second time — not an error.

## A package of people: export, preview, import

**Export** — `POST /v1/admin/people-transfer/export` with the rooms (and,
optionally, other iDs) whose people should travel. The package holds the
owners, members and team members of those rooms, and for each person: iD,
name, the profile *proposed*, whether this node attests that ORCID verified the
iD, the groups — and, since 1 Jan 2027, the language and the picture the
person chose (`lang: {value, at, from}`, `picture: {sha, at, from}`; a picture
taken away by the person is `sha: null` with its date), with the bytes of the
pictures after the people (`pictures: {iD: base64 JPEG}`, at most 4 MB in all:
the others arrive at the first synchronisation). **No password, no token, no
e-mail.** It is signed with the node's key; the version stays `1`, and a node
of before imports it ignoring the new fields (tried with v1.6.0-dev.182). The
import answers `travel` with the counts (`lang`, `picture`, `removed`,
`waiting`, `unknown_clock`, `names`). Since 1 Jan 2027 the line of a person
whose name was written by ORCID carries `orcid_name: {value, at, from}`; the
preview says `name_here` (the name on this node), and the import leaves a
different name as a **proposal** (above, «The name from ORCID arrives as a
proposal»), never in place of the one in use.

```bash
curl -s -X POST -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"rooms": ["admin-2026-11-18"], "people": []}' \
  $NODE/v1/admin/people-transfer/export > package.json
```

```json
{
  "format": "em-people-transfer",
  "version": 1,
  "from": "em.localhost:8443",
  "made_at": "2026-11-18T20:35:30+00:00",
  "made_by": "0000-0002-1825-0097",
  "rooms": ["admin-2026-11-18"],
  "people": [
    {"orcid": "0000-0000-0000-0415", "name": "Prova Quarantuno", "profile": "creator",
     "verified": false, "test": true, "groups": []},
    {"orcid": "0000-0000-0000-001X", "name": "Test editor A", "profile": "super",
     "verified": false, "test": false, "groups": []}
  ],
  "groups": [],
  "public_key": "lU4HJvVretoyFHAM6bYN0c/+PLzH59bts91sTtAup6Q=",
  "signature": "2sfGhBF4BU03wEdLi4hI+zk1s1FiS1F8B85OXaxQsiyrWjqWK5KcluN1PJAyEeEXjRIEW6EIO2LGZ4yepwsuAA=="
}
```

**Preview** — `POST /v1/admin/people-transfer/preview` with the package as the
body. **It changes nothing.** It says whether the package is trusted and, if
not, why; and for each person the profile proposed beside the one they have
here today (`current`, `null` for someone new), and why an iD could not come
in (`refused`). Before the sending node was on the trust list:

```json
{
  "trusted": false,
  "why": "the node «em.localhost:8443» is not on this node's trust list: add its public key (fingerprint 26:47:b4:5f:c3:49:7e:96:fc:08:4a:04) first",
  "sender": "em.localhost:8443",
  "fingerprint": "26:47:b4:5f:c3:49:7e:96:fc:08:4a:04",
  "made_at": "2026-11-18T20:35:30+00:00",
  "made_by": "0000-0002-1825-0097",
  "rooms": ["admin-2026-11-18"],
  "people": [
    {"orcid": "0000-0000-0000-0415", "name": "Prova Quarantuno", "proposed": "creator",
     "current": "creator", "verified": false, "test": true, "groups": [], "refused": null},
    {"orcid": "0000-0000-0000-001X", "name": "Test editor A", "proposed": "super",
     "current": "super", "verified": false, "test": false, "groups": [], "refused": null}
  ],
  "groups": []
}
```

After trusting it, the same preview says `"trusted": true, "why": ""`. And with
the package changed by hand after signing — one proposed profile raised to
`super` — the preview still shows the content, but refuses it:

```json
{"trusted": false,
 "why": "the signature does not match the content: the package was changed after it was signed",
 "…": "the rest as above, with \"proposed\": \"super\" for 0000-0000-0000-0415 (abridged here)"}
```

**Import** — `POST /v1/admin/people-transfer/import` with
`{"package": …, "include": [iDs], "accept_profiles": [iDs]}`. An untrusted
package is a `409` with the same `why` as the preview. `include` chooses who
comes in (absent: everybody); a proposed profile is applied only to the iDs in
`accept_profiles` — everybody else keeps the profile they have here, and a new
person arrives as a `user`. Passwords never travel: each person gets a new one
on this node. A person the sender attests ORCID verified can receive a field
password here without signing in with ORCID first; the others are listed in
`to_verify`.

```bash
curl -s -X POST -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d "{\"package\": $(cat package.json), \"include\": [\"0000-0000-0000-0415\"], \"accept_profiles\": []}" \
  $NODE/v1/admin/people-transfer/import
```

```json
{"added": [], "updated": ["0000-0000-0000-0415"], "profiles_applied": [],
 "to_verify": ["0000-0000-0000-0415"], "groups_created": [],
 "groups_already_here": [], "notes": []}
```

## Verified, not verified, reconciled (E.D., 26 Dec 2026)

The ORCID check happens only at the institutional node; the field inherits the
trust with the signed package. Every person carries a **`verification`** read
from the register — in `GET /v1/admin/people` (with the counts and the sentence
`unverified_note`), in `PUT /v1/admin/people/{orcid}`, in `GET /v1/whoami` and in
`GET /v1/people` (the names tools put beside a signature):

| `verification` | means |
|---|---|
| `orcid` | ORCID verified the iD on this node (an ORCID sign-in seen by `/v1/whoami`, or the account linked) |
| `attested` | a node on the trust list attests it (`verified_by`, `verified_at`) |
| `unverified` | nobody verified it — shown wherever the name appears, with the sentence |
| `corrected` | the iD was wrong: `corrected_to` names the right one |
| `unknown` | not in the register |

**The name an ORCID sign-in leaves** (E.D., 28 December 2026). An ORCID sign-in
seen by `/v1/whoami` keeps the name ORCID gave, in the register. An iD the
register does not know is added as a `user`, with `added_at_sign_in` (when) —
an entry that keeps the name and nothing else: it does not make the iD
accredited, nor «on the node» for the rescue of a room, until somebody writes
it (the console, a package, the accredited list), which clears the mark. Every
person carries **`name_from`**: `orcid` (the name came from a sign-in, and the
next one refreshes it) · `hand` (written here with `PUT …/people/{orcid}` and
`name`: a correction, which **no sign-in overwrites**) · absent (a name from
before that date, a package or the list: a sign-in fills it only when empty).
The log says `person.added_at_orcid_sign_in` and `person.name_from_orcid`.

**Adding somebody without a network** — `PUT /v1/admin/people/{orcid}` with
`{"name": "…", "unverified": true}`: «I know who this is, I cannot verify».
The person is registered as such (`unverified_declared`, `unverified_at`, by
whom), can be given a field password, signs and works — what they sign is
theirs — and the answer carries the sentence that discourages without
forbidding. On somebody already `orcid` or `attested` the flag is ignored, with
a note.

**Reconciling at the first contact** — on the field node,
`POST /v1/admin/people/reconcile` with `{"peer": "<institutional>"}` (the peer
must be trusted and have an address, like the synchronisation). Every
`unverified` person (test people excepted) is presented to the institutional
node's signed door `POST /v1/sync/people`; its signed answer
(`em-people-attest`, addressed to this node, and taken only when signed by the
key this node trusts under the peer's name — the name the attestation is then
recorded with, whatever the other node calls itself) says for each:

* **attested** — ORCID verified them there (they signed in with ORCID): here
  `verified_by` fills in, the mark goes, the log says `person.attested`;
* **corrected** — a manager there corrected the iD (below): applied here too;
* **waiting** — with what is awaited; the institutional node keeps the iD in its
  register as `presented_by` that field, once.

```json
{"peer": "central.example", "reached": true, "presented": ["0000-0002-1694-233X"],
 "attested": ["0000-0002-1694-233X"], "corrected": [], "waiting": [], "notes": []}
```

Run again, nothing doubles: an attested person is no longer presented, a
correction is not applied twice, the institutional node keeps one record per iD.
A peer that does not answer, or an answer not signed by a trusted node, is
`"reached": false` with the sentence, and nothing changes.

**The travelling person in the same envelope** (1 Jan 2027, MICRO-angolo-5).
The field also sends the language and picture lines of every person it has
(`travel`, `travel_ids`); the institutional node takes the ones that win, and
answers with its own for the same iDs and the pictures it now waits for
(`want`). Then, **last and one per request**, the pictures
(`POST /v1/sync/people/picture`, signed both ways): the field gives the ones
awaited there and takes the ones awaited here. A line that drops during the
pictures leaves everything else written; the pictures wait for the next round.
The answer carries `travel`: `arrived` (what changed here), `sent_there`,
`skew_seconds` (how far the other clock was, travel included, taken away from
its dates; under 2 s it counts as zero), `pictures: {given, taken, why}`. A
change written before the machine restarted (Linux `boot_id` changed: a Pi
without a clock battery wakes at any hour) has an hour nobody knows: it is
sent as `clock: "unknown"`, dated at its arrival, and said so. An
institutional node of before answers without lines: `old_peer: true`, with the
sentence, and the rest of the round is done.

Every automatic round and every twinning round (`POST
/v1/admin/twinning/peers/{peer}/round`, which now answers `people` too) ends
with the same exchange; outside the window only the short lines go, the
pictures wait for a full round. By hand: `POST /v1/admin/people/travel` with
`{"peer": "<institutional>"}`; `GET /v1/admin/people/travel` shows the last
exchange with each peer (in this process's memory).

The name from ORCID rides in the same lines (`orcid_name`) and **goes down,
not up**: the field takes it from the institutional node's answer as a
proposal (`arrived.names`, with a note); the institutional door ignores the
field's, because there ORCID writes the name itself at every log-in. A node of
before ignores `orcid_name` as it ignored language and picture (tried with
v1.6.0-dev.182 and with the code of just before).

**Correcting an iD** — `POST /v1/admin/people/{orcid}/correct` with
`{"to": "<right iD>"}`, on either node. The roles in the rooms, the ownerships
and the groups move to the right iD; the wrong iD stays in the register as an
alias (`corrected_to`); the node's log writes `person.corrected` with who
decided. **What the wrong iD signed is not rewritten** — documents, stamps and
history keep the original attributor (the merge keeps it, a pinned version is
its bytes); `GET /v1/people` tells whoever shows the signature who it belongs
to. A second, different correction of the same iD is a `409`.

## Twinning a field node with a ticket (E.D., 27 Dec 2026)

Before this, twinning two nodes was four gestures by hand on two machines: the
trust, the address, the people package, the policy. Now it is a **ticket** and
a **receipt**, and the field always calls (the institutional node never needs
to reach it).

**1 · At the institutional node** — `POST /v1/admin/twinning/ticket`:

```bash
curl -s -X POST -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"field": "pi-campo", "rooms": ["scavo-2027"], "campaign_ends": "2027-03-31",
       "url": "https://em.cnr.example/em",
       "policies": {"enabled": true, "every": 300,
                    "window": {"from": "22:00", "to": "06:00", "tz": "Europe/Rome", "outside": "graph"}}}' \
  $NODE/v1/admin/twinning/ticket > risposta.json
jq .ticket risposta.json > pi-campo.emtwin
jq -r .fingerprint_spoken risposta.json      # read this aloud to the field
```

The ticket is a signed envelope (`em-twinning-ticket`) for that field alone:
this node's key, the root certificate (`ca`, or the file named by
`EM_TWINNING_CA_FILE`) and the address the field answers at (`url`, or
`EM_TWINNING_URL`), the rooms assigned, the people of those rooms (the same
signed package as `people-transfer/export`), the first policies (the words of
`PUT /v1/admin/sync/auto`: `enabled`, `every`, `window`), a nonce, **an expiry
seven days away**, and **the end of the campaign**. **No password, ever**: each
person chooses theirs at the first sign-in in the field — with the one-time
enrolment code whose check the ticket carries (below, 29 Dec 2026). The answer carries
`fingerprint` and `fingerprint_spoken` (`26 47 b4 5f …`): the two operators
compare it by voice — the moment trust passes between two people. Issuing again
for the same field replaces the ticket not yet used. A campaign already over is
a `422`. A window without a time zone this node knows is a `422` too (the rule
of `PUT /v1/admin/sync/auto`).

**Who manages the field** (E.D., 27 Dec 2026). `"operators": ["0000-…"]` names
the people who will be the field's operators: they travel with the ticket even
if no room names them, their proposed profile in the people package is
`super`, and everybody else's is `user`. The answer repeats them by name —
`"operators": [{"orcid": "0000-…", "name": "Anna Rossi"}]` — so whoever issues
sees whom they are appointing before handing the ticket over. Accepting the
ticket **applies** that profile, but only to the people the field does not have
yet: a person already there keeps their profile, and the answer says so in
`notes`. The manual import (`people-transfer/import`) is unchanged: there a
proposed profile stays a proposal until the receiving operator accepts it
(`accept_profiles`).

**2 · At the field** — `POST /v1/admin/twinning/accept` with the ticket and the
fingerprint you were read:

```bash
jq -n --slurpfile t pi-campo.emtwin --arg fp "26 47 b4 5f c3 49 7e 96 fc 08 4a 04" \
  '{ticket: $t[0], fingerprint: $fp}' |
curl -s -X POST -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d @- $FIELD/v1/admin/twinning/accept > accettato.json
jq .receipt accettato.json > pi-campo.receipt
```

Everything is checked first — the signature, **the fingerprint** (missing: `400`
with the ticket's, to compare; different: `409`, nothing written), that the
ticket was never used here, the expiry, the end of the campaign — and only then
written, together: the trust (under `name`, by default the name the ticket
comes from), the address and the root certificate, the people (attested by
that name: they can be given a field password), the policy (peer and rooms of
the ticket; left alone, with a note, when the automatic delivery already goes
to another peer). **The ticket is consumed**: a second import answers `409`
«this ticket was already used here on …». Expired: `409` «the ticket expired 1
day(s) ago (…): a ticket is valid 7 days … Ask the institutional node for a new
one». A name this node already trusts with another key is a `409`. The answer
carries `receipt`, signed with the field's key, and `receipt_fingerprint`.

**3 · Back at the institutional node** — `POST /v1/admin/twinning/receipt`
with `{"receipt": …}`: the field goes from **expected** to **seen**, and its key
enters the trust list under the name it signs with (`signs_as`, its own node
name, which need not be the ticket's). Until then the field's calls are refused
(it is not trusted). The same receipt twice: `"already": true`. A receipt for
the same ticket signed by another key: `409` («the same ticket imported on two
nodes»).

**Looking** — `GET /v1/admin/twinning` lists both sides: `fields` (the tickets
this node issued: `expected`, `seen`, `expired` with the sentence, `ended`) and
`institutional` (the tickets this node accepted). At the institutional node,
`GET /v1/admin/twinning/fields/{field}/waiting` says per room what the field may
take (`open`, `bytes_open`), what it may not and why (`withheld`), what is
missing here too — computed now from the rooms, never kept: what the field
already holds is known only when it calls. At the field,
`GET /v1/admin/twinning/peers/{peer}/waiting` asks the institutional node's plan
now and says per room `to_take`, `bytes_to_take`, `withheld`, `room_here`.

**The round** — `POST /v1/admin/twinning/peers/{peer}/round[?mode=graph]` at the
field does now what the automatic delivery does at each round: for each room of
the ticket, push what is here, then take what waits (`docs/REST-API.md`, «The
pull»). A room not yet here is only taken (`push_skipped`). Each room's report
has the push's outcome (`done`, `sent`, …) and the pull's (`pull.done`,
`pull.taken`, `pull.bytes_taken`, `pull.seconds`), separate.

**The people go first** (1 Jan 2027). Before any byte, each round sends the
room's people to the institutional node (`POST /v1/sync/access`) and takes
theirs (`step: access`), in every mode and even outside the window — the
report says it in `access` (the push) and `pull.access` (the pull):
`{sent, done, why, room: {taken, changed, people} | {taken: false, missing:
true, why}}`. `people` is the merge's answer: `added`, `role_changed`
(`[{orcid, before, after}]`), `taken_out`, `kept` (`[{orcid, why, role_here?,
role_there?}]`), `not_readded`. A role follows the other node only while it is
that node's: **once a manager of the room changes it here** — `PUT
/v1/rooms/{id}/members/{orcid}`, a transfer of ownership, or an invitation of
this node (`POST /v1/join`) — it is this node's, and a delivery will not move
it; it shows up in `kept` with both roles, for a person to decide. A room the
lane names and this node does not have is not created (`missing`): it comes
with the room's delivery. The lane is not refused while somebody is working in
the room — a role taken away reaches the person at their next write, and the
session of «Open with EMStudio» is not renewed past its ten minutes.

**The end of the campaign** — on the day after `campaign_ends` (UTC) the twinning
stops **and says so**: at the field, the plan (`GET …/sync-plan`), the delivery,
the reconciliation and the pull answer «the twinning with «cnr» ended on
2027-03-31 …»; `GET /v1/admin/peers` shows `twinning: {"ended": true, "why":
…}`; at the institutional node every signed door (`/v1/sync/ask`, `access`, `bytes`,
`corpus`, `room`, `people`, `pull`) refuses that field with `403` and the same
kind of sentence, and the field's state is `ended`. What is on the field stays
there. A new campaign is a new ticket. A node trusted by hand, without a
ticket, has no such date — and takes nothing: the pull door answers only for the
rooms of a ticket.

**Two institutional nodes for one field** is not built and not prevented: a
second ticket from a second node is accepted like the first, under its own name.

### The field's disk: encryption is an operating recommendation

Revoking a field node (`DELETE /v1/admin/trusted-nodes/{name}` at the
institutional node, or letting the campaign end) stops it from being accepted
**from then on**. **It does not call back the bytes already written on the
field's disk**: a stolen field node carries whatever it took. The only answer
to theft is that the disk be encrypted, and that is not StratiGraph's code —
it is how the machine is set up (E.D., 27 Dec 2026):

* **Mac** — System Settings → Privacy & Security → **FileVault** on (or
  `sudo fdesetup enable`); keep the recovery key away from the machine. With
  FileVault on, the data volume (Docker's disk image included) is encrypted at
  rest.
* **Raspberry Pi** — the SD card or SSD is not encrypted by default. Put the
  node's data (the Docker volumes, `EM_PEOPLE_DIR`, the asset store) on a
  **LUKS** partition: `sudo apt install cryptsetup`, `sudo cryptsetup luksFormat
  /dev/sdX2`, `sudo cryptsetup open /dev/sdX2 emdata`, `mkfs.ext4
  /dev/mapper/emdata`, mount it where the stack keeps its volumes, and unlock it
  at boot (a passphrase typed by the person in charge, or a key on a USB stick
  that does not travel with the Pi). Without the passphrase the card is noise.

Whoever runs a field node says in the campaign's documents whether its disk is
encrypted: revoking the keys is a promise about the future, encryption is the
only one about the past.

**Files under embargo go down to the field** (E.D., 27 Dec 2026). A file under
embargo that belongs to a room assigned to the field travels with the room, and
the field's gate applies the same embargo to whoever reads it there — so the
archaeologist works with all their files. The responsibility is the operator's:
**a field node that receives material under embargo goes on an encrypted
disk**, and revoking its trust does not call back the bytes already written.

## How one gets into a field node: the enrolment code (E.D., 29 Dec 2026)

A field node cannot let people in with ORCID, not even with a network: it is
not registered with ORCID and has neither a fixed address nor a public domain.
In the field there is always a personal password, and setting it by hand on
every node for every person was «complicated and not thought through».

```
POST /v1/enrol                    public — {orcid, code, password}
GET  /v1/me/enrolment-codes       signed in, on the institutional node
```

**The code.** When the institutional node issues a ticket, it makes one
**one-time enrolment code** per person it attests ORCID verified (and per test
person, where test people are on): ten characters from Crockford's thirty-two,
in two groups (`K7Q4M-2XWPN`), about 50 bits. The answer of
`POST /v1/admin/twinning/ticket` shows them once (`enrolment_codes`, for
whoever hands them out on paper) and says who travels without one and why
(`without_enrolment_code`: not verified, so the field could not attest them).
Each person reads their own, signed in with ORCID at the institutional node:
`GET /v1/me/enrolment-codes` → `{field, code, campaign_ends, ticket_expires_at,
valid_hours, usable_until_at_most}`. The list of fields for operators
(`GET /v1/admin/twinning`) says how many codes, never which.

**What the ticket carries is not the code.** It carries `one_time_enrolment`:
for each person a 16-byte salt and the 32-byte scrypt of the code
(`scrypt-n16384-r8-p1`), a `valid_hours`, and a `what` that says in words what
the block is. Whoever finds the ticket file on a stick learns nothing usable;
the field node, in a trench, holds no code in clear. The ticket's guard is
unchanged: no key named like `password`, `secret`, `token` or `hash`, at any
depth — and the enrolment block has a closed shape (only those keys, that
scheme, those lengths, at most 168 hours), so it cannot become the pocket of a
real credential. A ticket whose block has another shape is not signed (`422`)
and not accepted (`400`, nothing written).

**On the field.** Accepting the ticket writes the checks, valid **72 hours from
the import and never past the end of the campaign** (counted from the import
because before it there is nowhere to use the code). The answer says how many
people and until when (`enrolment_codes`, `enrolment_valid_until`). The person
then sends `POST /v1/enrol` once, with no token — it is the door for whoever
cannot have one yet:

* right code → the password is set **as chosen, not temporary**; the code is
  spent, and works nowhere else (`200`, `{enrolled, used_at, way, next}`);
* the same code again → `409`, with when it was used and «tell the manager» if
  it was not you;
* expired → `409`, with how long ago; wrong → `403`, with the attempts left;
  five wrong codes close it → `423`;
* no code for this iD here → `404`, «ask the manager of this node»;
* a password shorter than the node's minimum (4 on a field node, 8 elsewhere:
  see below), Keycloak not reachable or refusing, or the password rule of
  `password_way` not holding → the code is **not spent**.

A person who is not in the ticket, or whose code expired or closed, gets the
password by hand as before (`POST /v1/admin/people/{orcid}/password`).
A new ticket from the institutional node brings new codes, used or not.

## Trial users (E.D., 1 Jan 2027)

From 29 December 2026 to 1 January 2027 the trial was a MODE of the node,
`EM_NODE_TRIAL`: a variable that declared «weak passwords by choice» and, from
the morning of 1 January, opened the field-password door of an institutional
node to anybody. E.D.'s decision the same day: **trial users, not a trial
mode**. A mode is configuration — invisible until somebody reads it, and its
meaning can change under whoever turned it on (it did, in three days). A user
is a thing: it sits in a list, it is seen, it is deleted, and deleting it is a
gesture. Measured before the change: a node with the switches on and no test
people shouted anyway, and a node whose switches were turned off after test
people were created was silent while those people stayed in the register.

**The mark.** A person in the register is marked by the node manager:

```bash
curl -s -X POST -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"why": "collaudo del Pi, gennaio 2027", "i_confirm_trial_user": true}' \
  $NODE/v1/admin/people/0000-0002-1825-0097/trial
```

`why` is required and stays beside the mark (`trial_at`, `trial_by`,
`trial_why` in `people.json`); `i_confirm_trial_user: true` is required, like
`i_answer_for_this_id` for an enrolment code — without it `400` and nothing is
marked. `404` for a person not in the register (add them first), `409` for a
corrected iD, operators only. The answer is `{person, node, marked}`: the
person as `GET /v1/admin/people` shows them, and the node's `trial` block. A
test iD (`0000-0000-…`) is a trial user **by definition**: the answer says so
and writes nothing. Both gestures are in the node's log
(`person.trial_marked` with `why`, `person.trial_unmarked`).

`DELETE /v1/admin/people/{orcid}/trial` removes the mark. On an institutional
node it also removes the person's password from their Keycloak account (a
password already given would still open the realm's page): the answer says
what happened in `keycloak`, and when Keycloak is not reachable it says to
remove it by hand. On any other node the password stays, and the answer says it
may be shorter than the node's minimum. A test iD answers `409`: take the
person off the node instead. Taking a person off the node
(`DELETE /v1/admin/people/{orcid}`) takes the mark with them, and disables the
account as always.

**Three consequences, and only these.**

1. *The weak password belongs to the person, not the node.* A trial user's
   password may be as short as the field's (4 characters) on any node; for
   everybody else the node's minimum stands. `GET /v1/admin/people` says
   `password_min_length` for each person.
2. *On an institutional node the password door opens for trial users only.*
   `POST /v1/admin/people/{orcid}/password` gives them a password with the way
   `trial`; for anybody else the rule of 19 December is intact (`409`). The
   three ways of the field (ORCID here, attested, declared) do not open it on
   an institutional node: only the mark does. `POST /v1/enrol` and the sign-in
   by name stay field-only. This replaces the «institutional trial node» of the
   morning of 1 January: the door is no longer a property of the node.
3. *The node counts them and says so.* Not a switch to believe: a number read
   in the register. On the card (`GET /v1/node` → `trial: {on, count, by, it,
   en, password_door?}` — the number, never the names, because anybody reads
   the card), in `/v1/auth-config` (`trial`, same block), in the `host_info` of
   every room (`trial`, same block, so that the editor can paint it red), in the
   preflight (`preflight: declared — TRIAL USERS: n active …`, counted in the
   register the environment names), and in the console: a fixed notice under
   the bar on every panel, big and red, the first check of the node
   (`trial-users`), and in People a «trial user» tag, a filter, and the tab
   «Utente di collaudo» with the mark, the reason and the confirmation. The
   names live where people already live: the console and
   `GET /v1/admin/people` (`trial_user`, `trial: {at, by, why, by_definition}`,
   `trial_users`).

`EM_ALLOW_TEST_PEOPLE` stays what it is — the switch that allows fictitious iDs
— and an institutional node still refuses them. So on the Pi the trial users
are **real people with their own iD**, marked, not test iDs.

**`EM_NODE_TRIAL` decides nothing.** It opens no door and declares nothing. If
it is still set, the preflight (`EM_NODE_TRIAL IS SET AND DOES NOTHING …`) and
the console (check `trial-var-retired`) say so, so that no node stays convinced
it has a notice it no longer has. A node that had it on — for the notice, or
for the door — is, from this version, a plain node of its kind.

Opening the Templu Mare room on the Pi, then: the Pi stays
`EM_NODE_KIND=institutional` (and `EM_NODE_TRIAL` can go); add the owner and
whoever tests in People if the register does not know them, mark each as a
trial user with the reason, give the password (4 characters are enough), sign
in at the realm's page with the iD and that password. The day the Pi becomes
a real node, delete those users — or remove the mark — and the door closes by
itself.
(The shorter password of a field node, below, is a rule of every field node,
trial or not, and is declared on its own.)

## Entering a field node with a phone (E.D., 29 Dec 2026)

An ORCID is sixteen digits with dashes. Typing it on a phone, on a site, with
dirty hands, is what made the field node impractical — more than the password.
Five decisions of E.D.; the reasons in full are at the head of
`app/field_entry.py`.

```
GET  /v1/admin/twinning/fields/{field}/cards?field_url=…   institutional, operators
POST /v1/field-sign-in            public — {who, password[, new_password]}
POST /v1/field-sign-in/refresh    public — {refresh_token}; every node that gives passwords
POST /v1/admin/field/enrolment-code   field, operators — {orcid, name, i_answer_for_this_id}
GET    /v1/admin/field/waits           field, operators — who waits after five wrong passwords
DELETE /v1/admin/field/waits/{orcid}   field, operators — lift that person's wait
```

**1 · The card with the QR.** On the institutional node, Sincronizzazione →
the twinned field → «Stampa le cartoline» prints one card per person of the
ticket who has a code, ready to cut: name, iD, the QR, the code written out,
and **in words when it expires** — the exact date once the field's receipt
brought it (the field computes it at the import and signs it into the
receipt), before that «72 hours from when the field accepts the ticket, at the
latest until …». The QR carries an **address of the field node**:
`https://<field>/home/enrol.html#v=1&id=<iD>&n=<name>&c=<code>`. A URL because
the camera reader of any phone opens a URL with a tap and only displays plain
text — a text block of our own would be an invented format that only our
pages read. The data are in the **fragment** (after `#`), which a browser
never sends to a server: they reach no proxy log and no node log; the page
reads them, greets the person by name, asks only for the password they choose,
and sends `POST /v1/enrol`. No internet needed: the address is the field
node's on the site's network. The institutional node does not know that
address, so whoever prints writes it (`field_url`), each time: the panel keeps
nothing on the device.
The QR lives as long as the code it carries. Who printed, and when, goes to
the node's log (`twinning.cards`); the codes never do.

**2 · Signing in by surname.** Only on a declared field node, at its entrance
(the console's door shows «Il tuo cognome, o il nome» beside the realm's
buttons when `GET /v1/auth-config` says `field_sign_in`). The node looks in its
register for the people whose name holds every word written, whole words, no
case, no accents, and tries the password on each in Keycloak with its own
client (`EM_FIELD_SIGNIN_CLIENT_ID` / `_SECRET`; the dev compose passes
`em-server` and its per-node secret, so existing field realms need no change).
**Two people with the same surname are told apart by their password**: each
has their own, and the one it is right for gets in; no list of namesakes and
no iD is ever shown. Only when the same password is right for both — which
only somebody who knows it can find out — the answer asks for first name and
surname. A temporary password given by the manager answers `must_choose`, and
the door asks there for the person's own.

*Changed on 1 January 2027* (E.D., 12:44, question C1 of the study «who I am
and where I work»). Until then a name that matched nobody answered exactly like
a wrong password, on purpose. Now the node tells the outcomes apart on its own
register — Keycloak answers the same in both cases — and every answer carries a
`reason` and the sentence in Italian and English: `not_listed` («Su questo nodo
«Rossi» manca dall'elenco. Chiedi a chi gestisce il nodo di aggiungerti.», with
the node card's `managed_by` when it is written), `wrong_password` («Rossi è in
elenco; la password è un'altra…»), `first_time` (on the list, no password here
yet; `card_code` says whether the code on their card waits for them, otherwise
the first password comes from the manager), `must_choose` (the temporary
password, as before), `too_many` and `same_name`. Statuses and keys of before
stay (401, 409 with `must_choose`, 429), so StratiField and earlier consoles
keep working. The console's door shows the node's sentence in its own
language. The institutional node does not change.

**After five wrong passwords, the wait that grows** (E.D., 1 January 2027,
13:38: «the wait that grows, never the lock»). Per person, from the fifth wrong
password: 30 seconds, then 1, 2 and 5 minutes, and there it stays. The answer
says the seconds left (`retry_after`, `Retry-After`). The panel **Campo** shows,
at the top, who is waiting — name, wrong passwords, seconds left — with «Togli
l'attesa» beside each (`GET /v1/admin/field/waits`,
`DELETE /v1/admin/field/waits/{orcid}`, operators; `person.field_wait` and
`person.field_wait_lifted` in the node's log, never a password). A right
password clears it. Whoever is already in stays in: the wait does not touch an
open session or its renewal. With two namesakes a wrong password counts for
both, because the node cannot know which of them typed it; a `first_time` or a
`not_listed` answer counts for nobody. In memory, as before: a restart, or an
hour without errors, starts from zero. The field realms of this repository
leave Keycloak's own brute-force detection off (`bruteForceProtected` is not
set), so the wait here is the only one; a realm that turns it on adds its own,
which can lock an account for a while.

**3 · Four characters on a field node, declared.** Every field node, not only
in trial mode: a local network, a site, machines made for it, and a password
typed twenty times a day on a phone. The institutional node does not change
(8). The node **declares** it, because a signature is worth the door it came in
by: `GET /v1/node` → `sign_in` (`regime: field`, `min_length: 4`, `by_name`,
and a sentence in Italian and English), the preflight
(`preflight: declared — FIELD SIGN-IN …`), `GET /v1/auth-config`
(`password_min_length`), and the **twinning receipt**, signed: the
institutional node keeps it per field and shows it in `GET /v1/admin/twinning`
(`field_sign_in`) and in Sincronizzazione beside the field. The console's
password fields and `dev-stack/offline-password.sh` follow the same number.

**4 · The reset from the phone.** The panel **Campo** (only on a field node,
only for whoever manages it) is narrow on purpose: write part of a name, pick
the person, give them a password. It is the same route,
`POST /v1/admin/people/{orcid}/password`, and stays **temporary** as that route
makes it: at the next sign-in — by name, too — the person chooses their own.

**5 · A code from the field manager, who declares the iD.** Somebody arrived on
the site who is not in the ticket. In the panel Campo, or with
`POST /v1/admin/field/enrolment-code`, the manager of the field node issues
them a code, to be told aloud or scanned from the manager's screen, and
**declares their ORCID now**, answering for it (`i_answer_for_this_id: true`,
or nothing is issued). The risk is written where the iD is typed and in the
answer: *if the iD is wrong, when the field talks to the institutional node
again the person's work will hang on an identity that does not exist, and will
not reconcile by itself.* The check digit (ISO 7064 11,2, the last character)
is verified as it is typed and again on the node: an iD that does not hold is
refused at once, with the reason, **never corrected**. The person is marked
«not verified», like somebody added by hand without a network; the node
records who issued, for whom, with which iD and when (`person.field_code` in
the log; the code itself never). Same shape and life as the institutional
node's code: once, 72 hours, never past the end of the campaign; a second code
while the first is usable is refused.

**The reconciliation exists.** At the next `POST /v1/admin/people/reconcile`
the field presents the people it could not verify to the institutional node,
and for each one added with a code it says so (`how: field_code`), with who
declared the iD and when. On the institutional node the person is kept as
presented (`presented_by`, `presented_how`, `presented_declared_by`,
`presented_declared_at`, all in `GET /v1/admin/people`), and the panel of the
27th — Sincronizzazione → the people of the pair → «Crea la persona qui» — is
the human step that makes them a person of the node. When they sign in there
with a real ORCID, the «not verified» mark falls as before.

**What the reconciliation does not give.** Once reconciled, the person has
access to the field nodes and to the rooms they were added to, and to nothing
else: no project opens to them because they were reconciled. Creating the
person adds no room and no group; the next ticket carries them only if they
are in one of its rooms. The sentence is in the answer of the issuing route
(`access`), in the panel Campo under the iD, in the institutional node's
answer to the reconciliation, and beside the click on the institutional node.

## The panel «Sincronizzazione» (28 Dec 2026)

The console has a panel for the pair of nodes (`app/node_admin/modules/sincronizzazione.js`,
operators only), in the order somebody meets the gestures: **twinning** (issue the ticket on
the institutional node, import it on the field node with the fingerprint typed as heard, take
the receipt back; the four gestures by hand — this node's key, trust, address and root
certificate, the knock — stay under «The four gestures by hand» for whoever repairs), **the
policies** (`GET`/`PUT /v1/admin/sync/auto`), **what is where** per room, **the people of the
pair**. A pair that is half done is shown half done: trusted without an address, a ticket whose
receipt has not come back, a campaign that ended.

**What is where is read now.** Each row asks `GET /v1/rooms/{id}/sync-plan?peer=…` when the
panel opens: safe there (`both`), only here (`to_send`, with the bytes), in transit, nowhere;
on a field node with a ticket, «to take» is `GET /v1/admin/twinning/peers/{peer}/waiting`,
asked now; on the institutional node, «what this node keeps for its field nodes» is
`GET /v1/admin/twinning/fields/{field}/waiting`. Nothing is recorded to draw the page. The
last deliveries come from `GET /v1/admin/sync/last`, which is what this process saw since it
started (the failures also stay in the register of problems).

**Send now** (policy 2) shows the plan first — how many files, how many MB, how many in
transit or nowhere — and offers *send everything*, *only the graph* or *not now*.

**The knock** — `POST /v1/admin/peers/{name}/knock` — resolves the host of the peer's address
**from this node** (from inside its container, which is what calls, and which often does not
see the mDNS the host machine sees), then asks the peer a signed question with nothing in it:

    {"name": "mac-dev", "address": "https://mac-dev.local:8443/em", "reached": false,
     "why": "https://mac-dev.local:8443/em did not answer: the name «mac-dev.local» does not
             resolve from this node (the resolver said: [Errno -2] Name or service not known). …",
     "resolution": {"host": "mac-dev.local", "numeric": false, "ok": false, "addresses": [],
                    "error": "[Errno -2] Name or service not known"},
     "hint": "A «.local» name is answered by mDNS … Write the peer's numeric address instead …"}

The same sentence now reaches every call to a peer (the plan, the delivery, the automatic
round, the reconciliation, the pull), because they all go through the same `_post`. A numeric
address has nothing to resolve; the certificate check then wants a certificate that names that
address, and when it does not, the knock says *that* instead.

**All the people of the node** (E.D., 27 Dec 2026). Beside the rooms of the ticket, a box —
off by default — fills the ticket's `people` with every iD `GET /v1/admin/people` lists,
except an iD corrected to another one (an alias: the right iD is on the list by itself). The
line under the box counts them before the ticket is issued, and the answer counts them again
(`people`). It is the list the route always took: there is no second way to say it in the
ticket. On the field nothing changes: they arrive as users, the operators are the ones the
ticket names, passwords never travel.

**The reconciliation is one click.** In «the people of the pair», each person not verified
says where they came from — presented by which field and when (`presented_by`,
`presented_at` in `GET /v1/admin/people`), added without a network, or arrived «to verify».
On an institutional node the row has **Create here and open the ORCID door**
(`PUT /v1/admin/people/{orcid}`: the person and the account the ORCID sign-in links to), and
says what happens next: the person signs in here with ORCID, the field's next reconciliation
brings the attestation down, and the «not verified» mark goes away by itself. On every node,
**Is the iD wrong?** is the correction (`POST /v1/admin/people/{orcid}/correct`): an alias,
roles and teams move, nothing the wrong iD signed is rewritten. A field node never talks to
ORCID, so it has no door button: there the way is «Reconcile now».

## Two field nodes on the same room (measured 27 Dec 2026)

An institutional node holds several field nodes (trust list and twinnings are keyed by name;
the pull decides room by room from the caller's own ticket). With two fields twinned on the
SAME room, measured with three nodes run from source and real signed envelopes:

* what each field adds (a file, a unit, an observation with its edge) arrives, signed by who
  made it (`created_by`, the field clocks' `by`); the bytes all arrive, sha256 intact; a third
  round adds nothing and doubles nothing, in any order;
* two fields writing DIFFERENT fields of the same unit: both stay, each with its clock;
* two fields writing the SAME field of the same unit: the newer clock wins, whichever field
  delivers first; within the same second (the clocks are at the second) the smaller iD wins.
  An older removal of a unit loses to a newer edit made on the other field, and the unit comes
  back. **The losing value does not stay in the institutional graph**, and no register there
  names it: it survives only in the losing field's own journal
  (`GET /v1/rooms/{id}/changes?detail=true` there), and its graph takes the winner at the next
  pull. A rule of precedence between two fields is not decided here.

## A node has a trash

Nothing the console removes goes away at once. A room or a file goes into the
**trash** first, stays there thirty days, and only then does the node empty it
by itself — the only deletion the node ever makes on its own. Removing for good
before then is a second, explicit gesture.

**What is in it** — `GET /v1/admin/trash`: the rooms and the files, each with
`purge_after`, the thresholds above which an operation in bulk asks for an
explicit confirmation (`bulk_rooms`, `bulk_bytes`), and the days:

```json
{
  "days": 30,
  "rooms": [
    {"room_id": "scavo-orfano-2026-11-18", "title": "Scavo rimasto senza nessuno",
     "trashed_at": "2026-11-18T20:36:19Z", "trashed_by": "0000-0002-1825-0097",
     "purge_after": "2026-12-18T20:36:19Z", "owner": "0000-0002-1825-0097",
     "…": "the rest of the room's description (abridged here)"},
    "… fourteen more rooms, trashed earlier on the dev stack (abridged here)"
  ],
  "assets": [],
  "bulk_rooms": 20,
  "bulk_bytes": 5368709120
}
```

A room goes in with `DELETE /v1/rooms/{room_id}` and comes out with
`POST /v1/rooms/{room_id}/restore` — both room routes, in `docs/REST-API.md`.

**The files.** `GET /v1/admin/assets` lists every file the node holds — size,
the rooms whose documents cite it, its home room, who brought it in, and a
`state`: `in_use`, `orphan` (no room cites it), `trash`, `missing` (cited but
not in the store). Filters: `state`, `room`, `by` (an uploader's iD), `limit`.
A 57-byte note uploaded into a room but not yet cited by its graph:

```bash
curl -s -H "Authorization: Bearer $TOKEN" \
  "$NODE/v1/admin/assets?room=scavo-orfano-2026-11-18"
```

```json
{"assets": [{"ref": "sha256:4308470d5962ef571532407133917510eeec0c3625d33e5da8908697548ee1a6",
             "size": 57, "rooms": [], "home": "scavo-orfano-2026-11-18",
             "uploaded_by": ["0000-0002-1825-0097"], "state": "orphan"}],
 "matched": 1, "bytes": 57, "truncated": false, "listed_from": "bucket listing (em-assets)"}
```

`DELETE /v1/admin/assets/{ref}` puts it in the trash. It refuses (`409`, with
the list of rooms) while any room or the resident corpus still points at the
bytes: an asset is addressed by its content, and removing it for one record
would take it from all of them.

```bash
curl -s -X DELETE -H "Authorization: Bearer $TOKEN" \
  $NODE/v1/admin/assets/sha256:4308470d5962ef571532407133917510eeec0c3625d33e5da8908697548ee1a6
```

```json
{"ref": "sha256:4308470d5962ef571532407133917510eeec0c3625d33e5da8908697548ee1a6",
 "removed": false, "rooms": [], "corpus": false, "in_trash": true,
 "purge_after": "2026-12-18T20:36:16Z"}
```

From there, `?for_good=true` on the same `DELETE` removes the bytes; and
`POST /v1/admin/assets/{ref}/restore` takes them back:

```json
{"ref": "sha256:4308470d5962ef571532407133917510eeec0c3625d33e5da8908697548ee1a6",
 "removed": false, "rooms": [], "corpus": false, "in_trash": false, "purge_after": null}
```

Asked again, it is a `404`: `"no asset 'sha256:…' in the trash here"` (the
digest abridged here). Over 5 GB in an hour, removing asks for `?bulk=true`.

## A room that does not read

The gate stays as it is. If a room's document will not read, the node cannot
rule out an embargo in it, so it does not serve the files it cannot check.
That can be every file a request asks for, not only that room's. What has
changed is that the operator now hears about it **at the first failed read**,
with the name of the room to repair. The person asking hears a sentence, and
never the room's name.

**Once per fault, not once per file.** The first failed read of a room writes
one line in the log at level `ERROR` (logger `stratigraph.rooms`) and opens an
entry. Later failures only add to `failures`. The first read that works again
closes the entry, writes one line at `WARNING`, and moves the entry to
`history`, which keeps the last fifty. The node has no channel for writing to
its operators (no mail, no webhook), and none was invented: the log and this
page are where an operator looks.

**Public, with no names**: `GET /v1/health` carries
`"room_reads": {"state": "degraded", "unreadable": 1}` (`"ok"` and `0` when
all is well). `ok` stays `true`, because the process is up, and an orchestrator
that restarted it would repair nothing.

**The rooms already broken are found at start-up** (MICRO-DTC7). As soon as
the node is up, a round in the background reads the document of every room
with the same read the gate makes, and opens the faults above — the same
entry, the same `ERROR` line — before anybody asks for a file. It does not
delay the start nor `/v1/health` (it waits `EM_ROOM_SWEEP_DELAY` seconds,
default 2, and every read runs in a worker thread); it opens **no working
copy** (it asks the store for the document and drops it); it goes **one room
at a time** with a pause between two (`EM_ROOM_SWEEP_PAUSE`, default 0.2 s);
a document larger than `EM_ROOM_SWEEP_MAX_MB` (default 64 MB) is not read by
the round but counted as `skipped` — the gate reads it at the first request,
as before. Measured on copies of two real studies: reading and walking a
document costs 3.3–4.4 times its size, plus the bytes, so the round stays
under ~350 MB at worst. A room somebody has open is `live`, and the round
neither reads nor closes it (the gate reads the working copy). A room that
reads closes its fault. `EM_ROOM_SWEEP=0` switches it off. `/v1/health` says
where it is, numbers only:

```json
"room_reads": {"state": "degraded", "unreadable": 1, "held_files": 0,
  "sweep": {"state": "done", "rooms": 165, "read": 164, "unreadable": 1,
            "rights": 0, "skipped": 0, "live": 0,
            "started": "2026-12-25T23:10:02Z", "finished": "2026-12-25T23:10:40Z"}}
```

`sweep.state` is `waiting`, `running`, `done`, or `off`.

**For the operator**: `GET /v1/admin/health` turns `verdict` to `degraded` and
lists the rooms in `room_faults`:

```json
{"room_faults": {
  "open": [{"room": "pozzo", "title": "Pozzo romano",
            "since": "2026-12-25T21:40:12Z", "last_failure": "2026-12-25T21:40:15Z",
            "failures": 5, "origin": "store",
            "error": "ValueError: the current revision of this room will not read",
            "last_readable_revision": 1,
            "what_to_do": "Revision 1 still reads: restore it from the operator's page (POST /v1/admin/rooms/pozzo/restore-revision). It is written as a NEW revision; nothing is deleted."}],
  "history": []}}
```

`last_readable_revision` exists only where the store keeps a history (the
Postgres `documents` table, which is append-only). It is the newest revision
before the current one that the gate's own reader can read. A directory of
files has no history, and `what_to_do` then says to restore the file from a
backup. If the store itself does not answer, `what_to_do` says to check that
the store can be reached.

**Repairing is a gesture.** `POST /v1/admin/rooms/{room_id}/restore-revision`
with `{"confirm_room_id": "<the room, again>"}` writes the proposed revision's
bytes again, as a **new** revision. Nothing is deleted: the broken revision
stays in the table as evidence, and nothing happens without the operator.
`"revision": N` picks a different one. The answer says what came back and
whether the room reads now:

```json
{"room": "pozzo", "restored_from": 1, "revision": 3,
 "sha256": "9c1f…", "reads": true}
```

The route refuses with `400` if the room is not named again. It answers `404`
for a revision that does not exist. It answers `409` if the store keeps no
history, or if the chosen revision does not read either.

**With people in the room** (MICRO-DTC8): the restore behaves as a repair
does. Their working copy is **retired** — it no longer saves, so no old copy
writes over the restore — they receive `room_repaired` (with `"method":
"restore"`) and are closed out with `4409`; opening the room again gives the
restored revision, and the restore is a compaction point (a history from
before it is not replayed). The answer counts them: `"retired_members": 2`.
What they had not yet saved is lost with the old copy, as in a repair.
The console shows the open faults on **Node Health**, with a button for the
proposed revision.

**What a person hears.** A file asked for during the fault gets a `503` with
`Retry-After: 300` and this `detail`, in English and in Italian: *«This node is
repairing its data: the file is here, try again later. … — Questo nodo sta
riparando i suoi dati: il file c'è, riprova più tardi.»* It does not include the
name of the broken room.

## An embargo that does not read

A document can READ and still lose what says who may read a file: an
`EmbargoNode` without an `id` (its `has_embargo` edge reaches nothing), a
resource whose `data` is a string (no `checksum`: the file drops out of the
rights), a `has_embargo` edge whose far end is missing, a study whose own
graph-scope embargo the library cannot read. The gate passes over them in
silence; since MICRO-DTC8 the node does not (`app/rights_damage.py`).

**What is looked for.** Every piece that carries or could carry rights — an
embargo, a licence, an author, the study's closure, the link to a file — and
that the rights walk would skip: a container, graph, node or edge that is not
an object; `nodes`/`edges` that are not lists; a header that is not an object;
a node naming a file without an `id`; a licence/embargo/author node without an
`id`; a node whose `data` is not an object; a `checksum` that is not text; a
`has_license`/`has_embargo`/`has_author` edge without an end or whose end is
not a node of its graph; a chain edge (`has_linked_resource`, `dtc_had_output`,
`dtc_had_input`) whose resource end is missing while its step carries rights;
an edge whose kind cannot be read. **Not** flagged: an embargo date nobody can
parse (s3Dgraphy's own decision: it is not a running embargo), duplicate ids,
tombstones, stratigraphic nodes without an id.

**Where.** Where the gate reads a room (at every rebuild of the digest index,
once per revision of a working copy) and in the start-up round
(`room_reads.sweep.rights` counts the rooms found so). The round also asks the
library for the study's embargo; the gate takes what the room itself found when
it read it (`Room.embargo`, once per working copy) — asking the library at every
revision would cost ~0.6 s on a 4 MB document.

**What happens.** The DTC6 fault opens, with `"origin": "rights"`, one `ERROR`
line, `findings` (code, where, sentence; the first ten), `whole_room` and
`held`. The files involved stay **closed for everybody** — `503`, the DTC6
sentence, never the room's name — in the book of repairs (the same `held_files`
as a repair, with `"damage": <fingerprint>` instead of a repair id). When which
files cannot be known, every file of the room is closed: those its document
names and those whose home is the room. A person opens them again with
`POST /v1/rooms/{room_id}/repair/release`; the **same** damage met again does
not close them a second time (its fingerprint is in the book, `damage`), a
different one does. The fault closes by itself at the first read that finds
nothing missing; the files stay closed until a person decides. A fault of
origin `rights` is not closed by an ordinary read of the room (the room reads:
that is the point), and it replaces an open `store`/`document` fault of the
same room (and is replaced by one) — the history says `replaced_by`.

Measured on 26 Dec 2026 on the latest revision of the 171 rooms of the
development node (read-only, a copy in `/tmp`): no room is touched by the rules
above; nine rooms have rights edges at all.

## A room that does not open

When the document of a room cannot be opened at all (the store raises, the
bytes are not a document), the door says it in a way a client recognises,
distinct from the network and from permissions:

* the WebSocket sends `{"type": "room_unreadable", "payload": {"room", "code":
  "room_unreadable", "detail", "may_repair", "repair"}}` and closes with
  **`4503`**;
* the HTTP routes answer **`503`** with `X-EM-Room-Unreadable: true`,
  `Retry-After: 300` and `{"detail", "code": "room_unreadable", "room",
  "may_repair", "repair"}`. A route that asks for a FILE keeps the DTC6
  sentence, without the room's name.

`may_repair` is true for the node's operator and for whoever manages the room,
read from the grants and the operators' list, never from the document; then
`repair` is `/v1/rooms/{room_id}/repair`. Somebody with no grant in the room
hears what they hear at any closed door (`4401`/`4403`, or the old `503`
without the header). A room that opens but has an open fault says it in
`host_info.room_fault`: `{"origin", "may_repair", "repair"}`, or `null`.

## Repairing a room

The repairer is s3Dgraphy's (`s3dgraphy.repair`, from MICRO-RIP1): it reads an
em.json from its bytes, names every fault with a stable code, and returns a
**new** document, what it did, what it lost, and the remnants it kept as they
were. The node adds what only the node knows: where the room lives, its earlier
revisions, the working copy open in memory, the log of its operations, and the
person who confirms. Nothing starts by itself and nothing is deleted.

When the s3Dgraphy pinned for the node predates the repairer, the routes below
answer `501` with a sentence saying so, and the DTC6 `restore-revision` and the
backup remain the ways back. `GET /v1/admin/repairs` and `GET /v1/admin/health`
(`repair_available`) say which case applies.

**Who.** The node's operator, and whoever **manages** the room (its admins, its
owner), read from the room's grants and never from its document, because the
document is what may not read. Everybody else gets `403`, and so does a room
manager asking for `/v1/admin/repairs`.

**The diagnosis writes nothing.** `GET /v1/rooms/{room_id}/repair` answers:

* `current`: the revision, the sha256, the size, whether the gate reads it, and
  the error in one sentence;
* `findings`: the repairer's diagnosis of the current bytes (`code`,
  `severity`, `message`, `where`, `cure`, `choices`, `key`);
* `fault`: the DTC6 fault of the room, if one is open; `needs_repair`;
* `earlier_revisions`: newest first, each with `reads` (Postgres only, since a
  directory keeps no history), and `reference_revision`, the newest one that reads;
* `live`: the working copy in memory, if one is open (members, unsaved
  operations);
* `methods`: the three ways back, each with `available` or `why_not`, `saved`
  (nodes and edges per graph), `lost`, `remnants`, `actions`, `pending`,
  `notes`, the files it would keep closed (`held`), its `sha256` and size:
  * `live`: keep the working copy in memory, when it reads and the repairer
    finds nothing in it that loses data. It is the most recent state there is;
  * `replay`: the last revision that reads, with the operations the room's log
    recorded after it applied again through the library. It is **used only when
    safe**: the log reaches back to that revision and has no unreadable line,
    every operation applies or is refused by the library without an error, the
    result reads, and it holds every node and edge the damaged document still
    holds. A record the log does not explain came by another path (a merge, an
    import, a hand), and a replay would lose it, so `why_not` names it. Layout
    positions never travel in the log; the notes say so;
  * `repair`: the repairer on the current bytes, with the last revision that
    reads passed as its `reference` (what came after a cut is taken from it,
    each piece marked);
* `recommended` (the first available of `live`, `replay`, `repair`),
  `proposal` (the recommended one, or `?method=`), and `basis`;
* `held` and `repairs`: the files this room's past repairs keep closed, and its
  last repairs.

`POST /v1/rooms/{room_id}/repair/preview` with `{"method": "repair",
"choices": {"<fault key or code>": "<choice>"}}` gives the same answer for that
method and those choices of the repairer. It also writes nothing.

**The gesture.** `POST /v1/rooms/{room_id}/repair/apply`:

```json
{"confirm_room_id": "scavo", "method": "repair",
 "basis": {"revision": 7, "sha256": "…", "live": null, "at": "2026-12-25T21:48:44Z"},
 "sha256": "<proposal.sha256, or the chosen method's sha256>"}
```

`basis` is the preview's, as it came. If the room changed meanwhile (another
revision, an operation in the working copy, somebody who opened it), the answer
is `409`: preview again. A `sha256` that is not the proposal the node computes
now is also `409`, and so is a method that is not available. Without the room
named again, or without `basis` and `sha256`, the answer is `400`. Then:

* the repaired document is written as a **new revision**. In Postgres the
  damaged revision stays in `documents`. A directory first copies the damaged
  bytes aside, to `<snapshots>/damaged/<room>.<instant>.em.json.damaged`;
* the working copy in memory is **retired**. It no longer saves, whether at an
  operation, at a `request_save`, at the deferred save, or when the last person
  leaves. The people in the room receive a `room_repaired` frame and are closed
  out with code `4409`. Opening the room again gives the repaired document.
  The repair is a compaction point of the room, so a client coming back with a
  history from before it is not replayed (`replay.reason: unsafe`) and takes
  the snapshot;
* the record goes into the node's book of repairs: `id`, `room`, `at`, `by`,
  `as` (operator, admin, owner), `method`, `from` and `to` (revision and
  sha256), `reference_revision`, `damaged_copy`, `actions`, `lost`, `notes`,
  `held`, `retired_members`, `reads`. The book is `<EM_ROOM_DIR or
  EM_SNAPSHOT_DIR>/repairs/book.json`, or memory when the node has neither.

**The embargo.** While a room does not read, the DTC6 caution applies. After a
repair, when what the repair lost carried rights (an embargo, a licence, an
author, the chain from a derivative to its source), the files whose rights are
no longer what an earlier state that reads said stay **closed for everybody**
(`503`, the same sentence as DTC6, never the room's name) until a person
decides. These are:

* each file whose rights record was set aside;
* every file of a graph where a rights node was set aside without saying which
  file it spoke for;
* every file whose rights differ from the damaged document (when the gate reads
  it), from the working copy, or from the last revision that reads;
* with no earlier state at all, every file the repaired document names.

`GET /v1/health` counts them (`room_reads.held_files`, no names);
`GET /v1/admin/health` lists them (`held_files`) and turns `verdict` to
`degraded`; `GET /v1/admin/repairs` lists them with every repair and every
decision. `POST /v1/rooms/{room_id}/repair/release` with
`{"confirm_room_id": "scavo", "digests": ["sha256:…"], "note": "why"}` (no
`digests` means all of the room's) opens them again. Who, when and why stay
in the book (`releases`).

**The console.** On **Node Health** every DTC6 fault has a *Diagnose and
repair* button (the fault's `what_to_do` names the route too), and any room can
be diagnosed by its id. The panel shows the diagnosis, the three ways with what
each saves, loses and keeps closed, and the button for each available way,
gated by typing the room's name. A section lists the files kept closed, each
with *Open again*. The texts are in English and Italian.

## The register of problems

Until MICRO-DTC8 a problem lived only in the container's log: lost when the
container was recreated, with no time and no order. The node now keeps a
register (`app/problems.py`).

**What goes in.** Every `5xx` answer (with its trace when an exception made
it), every `WARNING` and `ERROR` line of the node's own modules (loggers
`stratigraph.*`, `app.*`), the faults of the rooms (one entry per room and
origin), the synchronisations that did not complete (by hand and automatic),
the starts and the stops, and — only when switched on — the errors the tools
report.

**Grouped.** The same problem is ONE entry: `case` (the case number,
`P-1A2B3C4D`), `kind` (`http`, `log`, `room_fault`, `sync`, `lifecycle`,
`client`), `level`, `first_seen`, `last_seen`, `count`, `node_version` and
`versions` (the ones it was seen under), `route` (the route's template, e.g.
`GET /v1/rooms/{room_id}/asset/{ref:path}`), `logger`, `message`, `trace`,
`status` (`open`/`resolved`), `reopened`. A log line is grouped by its format,
not by the line with its values; an exception by its type and where it
happened (file and function, not line numbers). The case number is derived
from what groups the problem, so it is known at once: every `5xx` answer
carries `X-EM-Problem: P-…`, and a `500` made by an exception nobody caught
says it in its body (`problem`, and in the sentence of `detail`).

**No secrets, little personal data.** Bodies of requests and contents of
documents are never handed to the register. Every text it keeps is scrubbed:
bearer and basic credentials, JWTs, `user:password@` in URLs and DSNs, values
of keys named password/secret/token/api key/authorization/cookie/session, PEM
blocks; ORCID iDs and e-mail addresses become `<orcid>`/`<email>`. A person
(only the tools' reports carry one) is kept as this node's internal id
(`u-` + a keyed hash with the node's own salt), and those ids expire after
`EM_PROBLEMS_PEOPLE_DAYS` (30).

**It never slows the node nor brings it down.** Recording puts the event in a
bounded queue (`EM_PROBLEMS_QUEUE`, 5000; beyond it events are counted as
`dropped`); a thread writes in batches. If a write fails the node goes on, and
the register says it (`write_failures`, `last_failure`). It keeps
`EM_PROBLEMS_KEEP_DAYS` (90) days after an entry's last time, and at most
`EM_PROBLEMS_MAX` (5000) entries, the oldest by last time going first.
`EM_PROBLEMS=0` switches it off (the tests' setting).

**Where.** Postgres when the node has one (`node_problems` and
`node_problems_salt` in the documents' database, created at the first write;
the pool is shared); else `EM_PROBLEMS_DIR/problems.json`, or
`<EM_SNAPSHOT_DIR>/problems/problems.json`; else memory, which says it is not
durable.

**The routes** (the node's operator only):

| endpoint | what it does |
|---|---|
| `GET /v1/admin/problems` | The entries, newest last time first. Filters: `status` (`open` by default, `resolved`, `all`), `kind`, `level`, `route`, `q` (words in message, case, logger, route), `since`, `limit`; `trace=true` includes the traces. `register` says where it is kept, how long, the queue and the failures |
| `GET /v1/admin/problems/{case}` | One entry, with its trace |
| `POST /v1/admin/problems/{case}/resolve` | `{"note": "what was done"}` — a person's word. If the problem happens again it opens again by itself (`reopened` +1, `reopened_at`) |
| `POST /v1/admin/problems/{case}/reopen` | Open it again by hand |
| `GET /v1/admin/problems/export` | ONE file, the same filters (all entries by default): Markdown (a heading per problem, its facts, its trace in a code block), or `?format=json`. Readable by a person and by an assistant |

**The tools' reports, with consent** (MICRO-DTC9; E.D., 26 Dec 2026: «Concordo
su tutto»). `POST /v1/problems/report` is **on** (`EM_PROBLEMS_CLIENTS=0`
switches it off) and keeps an error of EMStudio (or another tool) only when:

- a **signed-in person** sends it — a node without sign-in (dev-no-auth)
  receives none, because nobody could take theirs back;
- the body **declares the consent with its date**: `consent: {"given": true,
  "at": "<ISO 8601>"}`. Without it: `403` and nothing is written — not in the
  register, not in the queue, not in the count of the limits.

Only **six fields** are kept: `error` (required), `trace`, `version`, `system`,
`gesture` (what the person was doing: the name of the action), `tool`. Every
other field is dropped unread. The node cleans them again whatever the tool
did (`scrub_client`): disk paths (`/Users/…`, `~/…`, `C:\…`, what is left of a
path cut by a space), addresses (URLs of any scheme, IPv4/IPv6), strings of 40
opaque characters or more, and what `scrub` already blanks (bearer, JWT,
`key=value` secrets, PEM, ORCID, e-mail). The last piece of a path stays when it
is a **code** file (`<path>/export.py`, `<address>/bundle.js:812:33`): it says
where the error is and names nobody's work; `US12.graphml` goes. A body over
`EM_PROBLEMS_CLIENT_MAX_BYTES` (64 KiB) is `413`; over
`EM_PROBLEMS_CLIENT_RATE` (30) reports per person or
`EM_PROBLEMS_CLIENT_NODE_RATE` (600) for the node in
`EM_PROBLEMS_CLIENT_WINDOW` (600 s) is `429` with `Retry-After`.

A report is **one entry per person** (`kind: client`; the sender's internal id
is part of what groups it), so that taking it back is exact; `detail.same_as`
is the same case number for the same error from different people. `detail`
holds `tool`, `tool_version`, `system`, `gesture`, `sender` (internal id),
`consent_at`. The entries stay **`EM_PROBLEMS_CLIENT_DAYS` (30) days** from the
last time — not 90: a report never outlives the id that lets its sender take
it back.

**Taking the consent back.** `DELETE /v1/problems/consent` (the signed-in
person) deletes every report that person sent: written, queued, or in the
writer's hands (each event is numbered as it is queued, and the writer skips
those of a sender who took the consent back up to that number). It answers
`{"withdrawn": true, "deleted": n}`, also when the reports are switched off.
A new «yes» afterwards starts again.

**What a tool reads first.** `/v1/health` → `tool_errors` (`receives`,
`keep_days`, `report`, `withdraw`, `fields`, `consent`, `max_bytes`,
`per_person`, `per_node`, `window_seconds`, `why_not`) and
`capabilities.tool_errors`. The exact shapes are in `docs/REST-API.md`.

`GET /v1/admin/problems` and the export take **`origin`**: `node` (the node's
own) or `tools` (what the tools sent); `register.clients` and
`register.client_keep_days` say whether the node receives and how long it keeps.

**The container's lines.** At start-up every line on the container's output
gets an ISO time in UTC and its level: `2026-12-26T09:12:03.120Z WARNING
stratigraph.rooms: …`. The node's own loggers write from `INFO` up
(`EM_LOG_LEVEL`); uvicorn's lines get the same formatter.

**The console.** The **Problems** panel lists the entries with the filters,
opens each with its message and trace, marks it resolved (or reopens it), says
when one came back, and exports the file. In English and Italian. The errors of
the tools are told apart (MICRO-DTC9): a filter «Node and tools / The node's
own / From the tools», a «tool: EMStudio» tag, the **tool's** version in the
version column, and in the details the system, what the person was doing, the
date of the consent, the same error from others, the sender as an internal id.

## The files the trash will not take

*MICRO-LF2, 27 Dec 2026.* Until then the trash asked who cites a file only of
the **current** revision of every room (`_who_mentions`), and of the resident
corpus. Now it also asks:

- every **pinned version** of every room (`POST /v1/rooms/{id}/versions`):
  always, for as long as the version is kept;
- every **automatic revision** of a room written in the last
  `EM_REVISION_PROTECT_DAYS` days (90). Only a store that keeps a history has
  them (Postgres `documents`); a directory or memory holds the current revision
  only, which was already asked.

The three deletions ask it: a photograph withdrawn from a room
(`DELETE /v1/rooms/{id}/asset/{ref}`), the operator's two gestures on
`DELETE /v1/admin/assets/{ref}` (with `bulk=true` too), and the node's own
emptying of the trash after thirty days — which asks the histories once for
every file due, and puts a protected file back out of the trash. Whoever is
refused reads which version protects the file, or which revision and until
when. A register that will not read protects (fail closed). A protected file is
not listed in `GET /v1/admin/assets/orphans`; pinning a version takes the
files it cites out of the trash.

Measured on the development node, read-only (855 revisions of 171 rooms,
359 MB): the current revisions cite 937 distinct files, the revisions of the
last 90 days 939 — two more, both in `podere-sette-2026` (revisions 1–5 of
22–23 Dec). None of the two has a record in `asset_home`, none is in the trash
or marked orphan, and no version is pinned yet: today nothing would change. One
question to the history costs about 0.4 s on that table.

## The store check

A slow round reads again the bytes of every file the node holds (the homes'
record and, where the store can list itself, the store) and computes their
fingerprint. A file whose bytes no longer give it — `changed`, `short`,
`missing`, `unread` — is an `ERROR` line of `stratigraph.store`, one entry per
file in the register of problems (`GET /v1/admin/problems`), and keeps the date
it was last found whole (`verified_at`) beside `failed_since`.

| variable | default | |
|---|---|---|
| `EM_STORE_CHECK` | `1` | `0` switches it off (the tests' setting) |
| `EM_STORE_CHECK_MBPS` | `8` | never faster than this many MB a second |
| `EM_STORE_CHECK_DAYS` | `30` | each file at most once in this many days |
| `EM_STORE_CHECK_EVERY` | `60` | minutes between rounds (a round stops at 90% of it) |
| `EM_STORE_CHECK_START` | `600` | seconds after start-up before the first round |
| `EM_STORE_CHECK_DIR` | `<EM_SNAPSHOT_DIR>/store-check` | where the dates go without Postgres (`asset_verified` with it) |

Files never verified come first, then the oldest. `GET /v1/admin/store-check`
(operators) says the totals (`known`, `verified`, `failed`, `never`), the
oldest date, the last round and, file by file, when it was last verified
(`failed_only=true` for the broken ones). `POST /v1/admin/store-check/run?limit=50&max_seconds=60`
makes a round now, within a bound, at the same speed; `409` while one is
running. A person reads the same date in `POST /v1/assets/held`.

## The rest of the console's routes

These were already described in `docs/REST-API.md` and `docs/NODE-CONSOLE.md`;
they are listed here so the console's whole API is on one page.

| endpoint | what it does |
|---|---|
| `GET /v1/admin/whoami` | Am I an operator? — `200` for everybody |
| `GET /v1/admin/rooms` | Every room on the node, declared or not, archived or not; `your_role` is the operator's own role in each (null where they have none — since 1 Jan 2027, before it said `owner` everywhere) |
| `POST /v1/admin/rooms/{room_id}/archive` | Archive any room of the node |
| `GET /v1/admin/storage` | What the node holds, and what does not line up |
| `GET /v1/admin/assets/orphans` | Assets a room's deletion left with no room |
| `GET, HEAD /v1/admin/assets/{ref}` | Download any asset, through no room |
| `GET /v1/admin/health` | The node's services, and how they are doing |
| `POST /v1/admin/sync/held` | Of these digests, which ones this node holds — the question a peer asks before it sends (at most 2000 at a time) |
| `GET /v1/admin/peers` · `PUT, DELETE /v1/admin/peers/{name}` | Where a trusted node lives: its address, and if needed its root certificate, for a node already on the trust list |
| `POST /v1/admin/peers/{name}/knock` | The test knock: one signed question with nothing to ask — `reached`, or `why`; and `resolution` (what resolving the address's host answered from this node) with a `hint` when the name does not resolve |
| `GET /v1/admin/sync/last` | Per room and peer, the last delivery that went through, the last that did not and why, the last pull — in this process's memory since it started, never a register |
| `GET, PUT /v1/admin/sync/auto` | The automatic delivery to a peer: on or off, which rooms, how often (every 300 seconds unless told otherwise), and the window at the field's hour (`window: {from, to, tz, outside}`, outside `nothing` or `graph`); the answer says when the next round falls, what it will do, and the first round inside the window |
| `GET, PUT /v1/admin/node-card` | Who manages this node (one free line, public on `GET /v1/node` as `managed_by`) and whose child it is (`parent`, `parents`, from the accepted twinnings) |
| `DELETE /v1/admin/people/{orcid}/picture` | Take a person's picture away (1 Jan 2027): the manager removes, never puts; a person taken off the node loses it too |
| `POST, GET /v1/admin/people/travel` | The travelling person (1 Jan 2027): exchange languages and pictures with a trusted node now; the last exchange per peer |
| `POST /v1/admin/people/{orcid}/name-proposal` | The name from ORCID, proposed by another node (1 Jan 2027): `accept` with the name read back (and `same_name: true` with a namesake), or `leave` — the same proposal does not come back |
| `GET, PUT /v1/admin/access-requests` · `POST /v1/admin/access-requests/{orcid}/accept` · `POST /v1/admin/access-requests/{orcid}/close` | The access requests to an institutional node (1 Jan 2027): the switch (off by default), the list (waiting first), accept with a profile (the same act as adding the person in People), close with an optional line; deleted after 90 days waiting, 30 after the outcome |
| `GET, PUT /v1/admin/ai-feedback` · `GET /v1/admin/ai-feedback/summary` · `GET /v1/admin/ai-feedback/entries` | The feedback on the AI tools (1 Jan 2027): the switch and the mechanisms collected, the picture per mechanism and per version, the feedback one by one — pseudonymous speakers, never an ORCID (`docs/AI-FEEDBACK.md`) |
| `DELETE /v1/admin/ai-feedback/people/{orcid}` | Every feedback of a person, deleted on their request |
| `POST /v1/admin/ai-feedback/export` | A zip for the phrasebook task force or ARC: the feedback with its room, and the recordings it names only where the speaker's consent is on; written in the voice archive's register of exports |

## Where to read more

The console as a person sees it is `docs/NODE-CONSOLE.md`; profiles, roles and
the rules about people, and `EM_OPERATORS`, are `docs/USER-MANAGEMENT.md`;
testing with people who do not exist is `dev-stack/TEST-PEOPLE.md`.
`EM_NODE_KIND` and `EM_ALLOW_TEST_PEOPLE` are in `docs/DEPLOYMENT.md`.
