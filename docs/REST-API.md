# The REST door of a room

*StratiGraph Server · written for project partners and for anyone building a
client. Every request and response on this page was run against the dev stack
on 17 October 2026, in the room `rest-2026-10-16`; nothing here is written by
hand except the abridgements, which say so. For the clickable reference, open
`/docs` on any node (`https://em.localhost:8443/em/docs` on the dev stack).*

## Two doors into the same room

A room is where a study is worked on: one Extended Matrix graph, the people who
may enter, and their roles. Since the beginning a room has had one door, a live
connection — the WebSocket `/v1/rooms/{room_id}/ws` — through which EMStudio,
EM-tools for Blender and StratiField on a tablet sit inside the room and see
every change the moment it is made. That door assumes that whoever uses it stays.
A phone does not stay. It is taken out of a pocket, used for a minute at the
edge of a trench, and put away again; the connection drops each time, and often
there is no network at all for an hour.

So a room now has a second door, made of ordinary requests. Whoever uses it
comes in, reads, writes, and leaves, and when they come back they ask what
happened while they were away. Both doors open onto the same room and the same
operations: a change written through one is seen through the other, and nobody
has to know which door the others are using.

What travels through both doors is the same thing: *operations*. Nobody uploads
a new version of the study. Every edit is a small, self-contained statement —
add a unit, set a field, link two units — stamped with who made it and when.
The room applies each one with the same library that EMStudio and EM-tools use,
and because operations are idempotent, receiving one twice changes nothing.
When two people change the same field, the more recent stamp wins and the
answer says whose value lost and what it was.

## The phone's cycle

The cycle has four steps, and they are the same whether the phone was away for
a minute or for a day. Every request carries a bearer token from the node's
identity service (`GET /v1/auth-config` says where to get one); below it is
`$TOKEN`.

**1 · Open: read the document and keep the cursor.** The first request returns
the room's document as it is now — the same document the socket sends to whoever
joins — together with a *cursor*: an opaque mark of the point the document
corresponds to. The role and whether it may write come with it, so the phone
knows before trying.

```bash
curl -s -H "Authorization: Bearer $TOKEN" \
  https://em.localhost:8443/em/v1/rooms/rest-2026-10-16/document
```

```json
{
  "room_id": "rest-2026-10-16",
  "cursor": "d33795c2:4",
  "taken_at": "2026-10-17T08:21:56Z",
  "role": "editor",
  "can_write": true,
  "gc_watermark": null,
  "graph_id": null,
  "doc": {
    "header": {
      "format": "em.json",
      "version": "1.0"
    },
    "graphs": {
      "rest-2026-10-16": {
        "graph_id": "rest-2026-10-16",
        "name": "REST · prova della porta senza socket, 17 ottobre",
        "nodes": [
          {
            "id": "US1",
            "node_type": "US",
            "name": "US 1",
            "…": "…"
          },
          {
            "id": "US2",
            "node_type": "US",
            "name": "US 2",
            "…": "…"
          },
          {
            "id": "US3",
            "node_type": "US",
            "name": "US 3",
            "…": "…"
          }
        ],
        "edges": [
          {
            "id": "US1__is_before__US2",
            "…": "…"
          }
        ]
      }
    },
    "…": "the rest of the em.json (abridged here)"
  }
}
```

The document and the cursor come from the same instant: the server reads one
and serializes the other without letting anything else happen in between. A
cursor ahead of its document would make the phone skip operations; that cannot
happen. Someone who is not a member of the room gets `403` (`{"detail": "not a
member of this room"}`), and a room that does not exist is a `404` and is not
created by being asked about.

`?graph_id=<id>` narrows the answer to one graph of the container, for a phone
that does not need the whole study; a graph the room does not have is a `404`,
and the answer's `graph_id` names the graph served (`null` when it is all of it).

**2 · Write.** The phone sends its operations in batches. A refusal is not an
error: an operation that is older than what the room already holds, or that was
already applied, comes back inside `refused` with a `200`, because sending it
again would be refused again for ever. A retry after a timeout is therefore
safe. Here a second editor rewrites a description that the first had written a
second earlier, and the answer reports it in `conflicts`, with the value that
lost:

```bash
curl -s -X POST -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"ops": [{"op": "update_field", "node_id": "US2", "field": "description",
                "value": "Piano in cocciopesto, lacunoso a sud.", "ts": "2026-10-17T08:21:57.299Z"}]}' \
  https://em.localhost:8443/em/v1/rooms/rest-2026-10-16/ops
```

```json
{
  "applied": 1,
  "refused": [],
  "kept": {
    "at": "2026-10-17T08:21:57Z",
    "gc_watermark": null,
    "…": "what the store kept (abridged here)"
  },
  "conflicts": [
    {
      "op": "update_field",
      "id": null,
      "applied": true,
      "node_id": "US2",
      "field": "description",
      "reason": "newer",
      "winner": {
        "by": "0000-0000-0000-0036",
        "at": "2026-10-17T08:21:57.299Z",
        "side": "op"
      },
      "loser": {
        "by": "0000-0000-0000-0028",
        "at": "2026-10-17T08:21:56Z",
        "side": "state"
      },
      "loser_value": "Piano in cocciopesto, integro nel settore nord."
    }
  ]
}
```

**3 · Do not move the cursor after writing.** The operations the phone has just
sent will come back in the feed, together with everybody else's. They are
recognised and change nothing (they are idempotent). A cursor pushed forward by
the phone itself would jump over whatever others wrote in the meantime.

**4 · Come back: ask what arrived after the cursor.** On its return the phone
asks for the operations that reached the room after its cursor, in the order
they *arrived at the server*. Each one has the shape of an operation frame of
the socket (`graph_id` and `op`), so a client needs one reader for both doors.
The `cursor` of the answer becomes the new one; `has_more` says there is another
page (`limit`, 500 by default and at most the `ops_batch_max` that
`/v1/health` announces; asking for more is a `413`).

```bash
curl -s -H "Authorization: Bearer $TOKEN" \
  "https://em.localhost:8443/em/v1/rooms/rest-2026-10-16/ops?after=d33795c2:4"
```

```json
{
  "room_id": "rest-2026-10-16",
  "granted": true,
  "after": "d33795c2:4",
  "cursor": "d33795c2:5",
  "count": 1,
  "has_more": false,
  "operations": [
    {
      "graph_id": "rest-2026-10-16",
      "op": {
        "op": "update_field",
        "node_id": "US2",
        "field": "description",
        "value": "Piano in cocciopesto, lacunoso a sud.",
        "ts": "2026-10-17T08:21:57.299Z",
        "author": "0000-0000-0000-0036",
        "auth": {
          "mode": "node_password",
          "attested_by": "em.localhost:8443"
        }
      }
    }
  ],
  "reason": null,
  "detail": null,
  "resync": null,
  "horizon": null,
  "compacted_upto": null
}
```

Asked again from the new cursor, the feed answers with nothing new and the same
cursor:

```json
{
  "room_id": "rest-2026-10-16",
  "granted": true,
  "after": "d33795c2:5",
  "cursor": "d33795c2:5",
  "count": 0,
  "has_more": false,
  "operations": [],
  "reason": null,
  "detail": null,
  "resync": null,
  "horizon": null,
  "compacted_upto": null
}
```

Why the order of arrival, and not the time written in each operation: the time
in an operation is the clock of whoever wrote it, kept on purpose so that a note
dictated in the trench at ten o'clock still says ten o'clock when it is
delivered at six. A phone that was offline from ten to eleven delivers, at five
past eleven, operations stamped between ten and eleven. Someone who had read the
room at eleven and asked «what is newer than eleven?» would never see them. The
cursor of this door counts arrivals, so they are seen. (The socket still uses
the written time for its own re-join; that is noted, and not changed here.)

**When the server cannot serve a cursor**, it says so with a `200`,
`granted: false`, a reason and a sentence — and **no new cursor**, because the
only way to get a new cursor is to read the document again. The reasons are
`no_cursor` (a first look), `no_durable_log` (this node keeps no log on disk),
`unknown_cursor` (malformed, from another room, from a log that has since
been rebuilt, or ahead of anything this log has issued), `incomplete` (the log no longer reaches back that far, `pruned`,
or never did, `began`) and `unsafe` (after the cursor, an operation arrived that is older than a
clean-up in which the room had already thrown some bookkeeping away). The remedy is always the same:
read the document again, then re-apply the phone's own unconfirmed work on top.

```bash
curl -s -H "Authorization: Bearer $TOKEN" \
  "https://em.localhost:8443/em/v1/rooms/rest-2026-10-16/ops?after=00000000:0"
```

```json
{
  "room_id": "rest-2026-10-16",
  "granted": false,
  "after": null,
  "cursor": null,
  "count": 0,
  "has_more": false,
  "operations": [],
  "reason": "unknown_cursor",
  "detail": "this cursor does not belong to this room's log — malformed, from another room, or from a log that has since been rebuilt: read the document.",
  "resync": "/v1/rooms/rest-2026-10-16/document",
  "horizon": null,
  "compacted_upto": null
}
```

## Two more questions a returning person asks

*What changed since I last looked*, counted rather than replayed — who wrote, how
many operations, which units — is `GET …/changes?since=<instant>`:

```bash
curl -s -H "Authorization: Bearer $TOKEN" \
  "https://em.localhost:8443/em/v1/rooms/rest-2026-10-16/changes?since=2026-10-17T08:21:56Z"
```

```json
{
  "since": "2026-10-17T08:21:56Z",
  "readable_from": "2026-10-17T08:21:56.001Z",
  "replayable_from": "2026-10-17T08:21:56.001Z",
  "durable": true,
  "operations": 1,
  "by_author": {
    "0000-0000-0000-0036": 1
  },
  "by_verb": {
    "update_field": 1
  },
  "units": [
    {
      "id": "US2",
      "operations": 1,
      "what": [
        {
          "verb": "update_field",
          "said": "corretta",
          "times": 1
        }
      ],
      "authors": [
        "0000-0000-0000-0036"
      ],
      "first_at": "2026-10-17T08:21:57.299Z",
      "last_at": "2026-10-17T08:21:57.299Z"
    }
  ],
  "detail": false,
  "names_are_current": false,
  "people": {},
  "oldest": "2026-10-17T08:21:57.299Z",
  "newest": "2026-10-17T08:21:57.299Z",
  "complete": true,
  "horizon": null,
  "truncated": false
}
```

### …and the same answer with the names in it

`?detail=1` resolves the identifiers against the document, which is what turns
a machine's answer into a person's. It was asked for by somebody reading the
panel beside the same room in pyArchInit: an id nobody recognises, a property
floating as if it were a unit of its own, «corrected ×1» that does not say
which field, and a relationship spelled `rap_…fc24_…fc26_overlies`.

Each unit then carries its `name` and `node_type`; a property carries
`belongs_to`, the unit it hangs from; `fields` names what changed and to what;
and `links` says a relationship in words — «US 1 copre US 3». Where the node
knows a person's name, `people` puts it beside their iD.

```json
{
  "detail": true,
  "names_are_current": true,
  "people": { "0000-0000-0000-0036": "Test person C" },
  "units": [
    {
      "id": "019f8043-…-fc24", "name": "US 1", "node_type": "US",
      "fields": [
        { "field": "data.colore", "said": "colore",
          "before": "Arancione", "after": "Grigio", "times": 2 }
      ],
      "links": [
        { "verb": "add_edge", "kind": "overlies", "said": "copre",
          "source": { "id": "…fc24", "name": "US 1", "node_type": "US" },
          "target": { "id": "…fc26", "name": "US 3", "node_type": "US" },
          "at": "2026-11-30T11:53:02Z" }
      ]
    },
    {
      "id": "…fc27_Interpretation", "name": "definition",
      "node_type": "property",
      "belongs_to": { "id": "…fc27", "name": "US 4", "node_type": "US" },
      "fields": [
        { "field": "description", "said": "description",
          "after": "Riempimento della buca di palo", "times": 1 }
      ]
    }
  ]
}
```

Two things this answer says about itself, because both would otherwise be
discovered the hard way.

**The names are the current ones** (`names_are_current`). The journal keeps the
operations, not the document as it was: it records that a field of node `…fc24`
changed, not «of what was then called US 1». So a unit renamed since shows
today's name on yesterday's fact, and a unit that was removed keeps its name —
a removal leaves a tombstone — with `removed: true` beside it, until compaction
takes the tombstone away and only the id is left.

**`before` is there only when the window really holds it.** An operation
carries the new value and not the old one, so the previous value is knowable
only when the same field was touched more than once inside the window. For the
first change in a window there is no `before`, rather than a made-up one;
whoever keeps a local copy already has it, and that is the right place for it.

Without `detail=1` the answer is exactly the one above it: a route that changes
shape under the people using it is another route.

*Who is here*, and who wrote recently even without sitting in the room (a REST
client never sits), is `GET …/who?since=<instant>`:

```json
{
  "seated": [],
  "wrote_recently": [
    {
      "author": "0000-0000-0000-0036",
      "last_at": "2026-10-17T08:21:57Z",
      "nodes_touched": 1,
      "seated": false
    }
  ],
  "left": [],
  "recent_after": "2026-10-17T08:21:56Z",
  "beat": {
    "every_seconds": 10.0,
    "quiet_after_seconds": 30.0
  },
  "counts": {
    "seated": 0,
    "in": 0,
    "quiet": 0,
    "left": 0,
    "wrote_recently": 1
  }
}
```

## Who is behind an iD

An ORCID is an excellent identifier and a poor thing to read. `GET /v1/people`
says the names this node can put to one, and nothing else — no profile, no
roles, no memberships: those live in `/v1/admin/people`, which an operator
sees. It takes a token, because a list of names is personal data and not a
shop window.

```bash
curl -s -H "Authorization: Bearer $TOKEN" \
  "https://em.localhost:8443/em/v1/people?ids=0000-0002-1825-0097,0000-0003-1415-9265"
```

```json
{
  "asked": true,
  "people": [
    { "orcid": "0000-0002-1825-0097", "name": "Anna Scavi", "known": true },
    { "orcid": "0000-0003-1415-9265", "name": "", "known": false }
  ]
}
```

An iD the node does not know comes back all the same, with an empty name:
whoever asked for ten iDs must get ten back, or they would have to work out
which one fell out. And a name is never guessed from an iD.

Without `ids`, the answer is everybody the node knows — the register plus the
accredited list — which is what lets an interface **offer** the person
responsible instead of asking somebody to type an identifier by hand.

**Who may ask.** Any token of the node, member of a room or not (E.D., 28
December 2026): pyArchInit reads names here, and so do the lists a person
responsible is chosen from. The rule «only a room's members read its people»
belongs to `GET /v1/rooms/{room_id}/people` below, which says who is *in a
room*; it does not narrow this route, which says *who an iD is*.

**Where the names come from.** The node's register of people. Since 28
December 2026 an ORCID sign-in seen here (`GET /v1/whoami` with `auth_mode:
orcid`) keeps the name ORCID gave: an iD the register does not know is added,
as a `user`, with that name; a name the register already has from ORCID is
refreshed. A name written by whoever looks after the node (`PUT
/v1/admin/people/{orcid}` with `name`) is a correction, and no later sign-in
overwrites it. A sign-in with the node's password writes no name.

## The names of a room's people

*28 December 2026, asked by EMStudio.* Reopening a room days later, of an
author who was not there and had no author node only the iD was left.
`GET /v1/rooms/{room_id}/people` gives the names the node knows for the room's
people — **to the room's members only**: a grant to the caller (owner, member)
or to one of their groups. A public room is read by everybody and makes nobody
a member: from outside, this route answers 403. Without a token, 401.

```bash
curl -s -H "Authorization: Bearer $TOKEN" \
  https://em.localhost:8443/em/v1/rooms/scavo/people
```

```json
{
  "room": "scavo",
  "people": [
    { "orcid": "0000-0001-5109-3700", "name": "Bruno Terra",
      "verification": "unverified", "member": true },
    { "orcid": "0000-0002-1825-0097", "name": "Anna Scavi",
      "verification": "orcid", "member": true },
    { "orcid": "0000-0002-9079-593X", "name": "Dario Sezione",
      "verification": "orcid", "member": false },
    { "orcid": "0000-0002-7183-4569", "name": "Gino Quota",
      "verification": "corrected", "corrected_to": "0000-0003-4521-3205",
      "member": false },
    { "orcid": "0000-0003-1415-9265",
      "verification": "unknown", "member": true }
  ]
}
```

* **Who is in the list.** The people with access today (owner, members, and
  the members of the groups that hold a role here) — `member: true` — and,
  with `member: false`, whoever has no access any more but brought stamps
  through this room (the `by` of the deposits in the stamp index) or signed
  operations of the room's log (the `author` the relay stamps on each
  operation, or the `created_by` of a node's birth; since 28 December 2026).
  A person who is a member, stamped and operated is **one entry**. An
  operation the log has already pruned (`KEEP_OPS`) or forgotten no longer
  brings its author.
* **Only iD, name and verification.** No role, no group: the access list
  stays `GET …/members`, for owner and admins.
* **`name` is absent** when the node's register has no name for the iD. It is
  never guessed, and the iD is never dressed up as a name.
* **`verification`** is the register's (`orcid` · `attested` · `unverified` ·
  `corrected` · `unknown`); an iD the register does not know is `unknown`. A
  name `unverified` is shown marked wherever it appears.
* **`corrected_to`** (since 28 December 2026) comes only with `verification:
  corrected`: the right iD the wrong one was corrected to.
* **A first ORCID sign-in leaves the name.** Since 28 December 2026 somebody
  who signs in with ORCID and was not in the register is added to it with the
  name ORCID gave (see «Who is behind an iD»), so they show up here with a
  `name` and `verification: orcid` instead of without a name.
* **Nothing is written** — not in the graph, not in the register.
* If the stamp index cannot be read, the list lacks the people it would bring
  and says so in `stamps_unread` (a sentence); the same for the room's log of
  operations, in `operations_unread`. Both fields are absent otherwise.

`GET /v1/people?ids=…` (above) answers the same question for any iD and any
token, and stays so; this one is bounded by the room, is read by its members
only, and says who is still in it.

## A room in the trash

*Run on 18 November 2026, on the same dev stack, in the room
`scavo-orfano-2026-11-18`.*

Deleting a room does not delete it at once. `DELETE /v1/rooms/{room_id}`, by
the room's owner or the node's operator and with the id repeated in the body,
puts the room in the **trash**, where it stays thirty days before the node
empties it by itself:

```bash
curl -s -X DELETE -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"confirm": "scavo-orfano-2026-11-18"}' \
  https://em.localhost:8443/em/v1/rooms/scavo-orfano-2026-11-18
```

```json
{"room_id": "scavo-orfano-2026-11-18", "deleted_at": "2026-11-18T20:36:19Z",
 "deleted_by": "0000-0002-1825-0097", "deleted_as": "owner", "complete": true,
 "errors": [], "removed": {}, "containers_kept": [], "assets": [], "orphaned": [],
 "blend_blobs_kept": [], "in_trash": true, "purge_after": "2026-12-18T20:36:19Z"}
```

Until `purge_after`, **`POST /v1/rooms/{room_id}/restore`** takes it back as it
was — members, invitations, history, container. The same people who could
delete it may restore it: the owner, or the operator.

```bash
curl -s -X POST -H "Authorization: Bearer $TOKEN" \
  https://em.localhost:8443/em/v1/rooms/scavo-orfano-2026-11-18/restore
```

```json
{"room_id": "scavo-orfano-2026-11-18", "title": "Scavo rimasto senza nessuno",
 "container_refs": ["scavo-orfano-2026-11-18"], "created_by": "0000-0000-0000-0423",
 "created_at": "2026-11-18T20:36:05Z", "archived_at": null, "trashed_at": null,
 "trashed_by": null, "purge_after": null, "implicit": false,
 "owner": "0000-0002-1825-0097", "members": [], "groups": {}, "your_role": "owner",
 "missing_refs": ["scavo-orfano-2026-11-18"], "born_with": []}
```

Asked a second time, the room is no longer in the trash: `404`,
`{"detail": "no room 'scavo-orfano-2026-11-18' in the trash here"}`. Anybody
else is `403`; and if, while the room was in the trash, another room took its
graph, the answer is `409` (not run here). The node's view of the whole trash,
rooms and files, is `GET /v1/admin/trash`, in `docs/NODE-ADMIN-API.md`.

To remove a room for good before the node does, the same `DELETE` carries
`"for_good": true` beside the confirmation, and only on a room already in the
trash: deleting for real is always the second of two gestures, and asked of a
room that is not in the trash it is a `409`. The room's files stay on the node
even then, as orphans if no other room holds them. Whoever removes more than
twenty rooms in an hour is asked to confirm with `?bulk=true` (`409` until
they do).

## Depositing an object with its story

Decision of E.D., 27 November 2026. Until today putting a file into a room's
bucket took five acts: a PUT of the bytes, a PUT of the stamp, and three acts on
the corpus. Any of them could be forgotten, and the gap between the first and
the last is the window in which a node holds bytes nobody can account for.

`POST /v1/rooms/{room_id}/objects` closes it. One request carries the file and
the record that says where it comes from, in the profile **`em-bucket-dtc/1`** —
the one EMStudio already writes, so every tool of the ecosystem describes a
deposit the same way. **Editor or above**; the depositor is the token's, never a
field of the body.

The body is `multipart/form-data` with the part `dtc` FIRST and the part `file`
after it. The order is required, and the server says so if it is wrong: the
record is read before the bytes, so that a deposit that cannot be described
costs nothing. A record alone, as `application/json` with `object.sha256`,
describes bytes the node already holds.

```
POST /v1/rooms/scavo/objects
Content-Type: multipart/form-data

--- part `dtc` (application/json) ---
{"profile": "em-bucket-dtc/1", "formalism": "dtc",
 "object": {"name": "nord.png", "media_type": "image/png"},
 "who": {"author": "Anna Rossi", "author_orcid": "0000-0002-1825-0097"},
 "when": {"made_at": "2026-09-14"},
 "source": {"dtc_kind": "photo", "family": "capture",
            "campaign": "Templum Mare 2026"},
 "transformation": {"technique": "fotografia digitale",
                    "software": "Metashape 2.1"},
 "rights": {"license": "CC-BY-4.0"},
 "target": {"room": "scavo", "lot_name": "Consegna del 27 novembre"}}
--- part `file` ---
the bytes
```

and the answer, really run on 27 November 2026:

```json
{"ref": "sha256:37f1ed70391043aeb39434da2601a7f09db279a8705f377f9d1bafa8f944ff73",
 "created": true, "size": 33, "media_type": "image/png", "home": "scavo",
 "acquisition_id": "65aef688-d4c8-572d-aec2-17ec590fdd95",
 "responsible": "0000-0003-1415-9265",
 "acts": {"resource": {"resource_id": "5491c005-…", "created": true,
                       "name": "nord.png"},
          "attribution": {"attributor": "0000-0003-1415-9265", "at": "2026-09-14",
                          "changed": {"author": "declared", "license": "declared"}},
          "acquisition": {"acquisition_id": "65aef688-…", "created": true,
                          "count": 1, "missing": [], "warnings": []}},
 "warnings": []}
```

`acts` is what the register did, act by act, passed through rather than
summarised: a client that is told "done" cannot see that its file joined a lot
it did not mean. Note the attribution's `at`: for a capture it is the day the
photograph was taken, not the day it was deposited.

**What is refused, and why.** Every refusal names the field. A record without
`rights.license` is `422 "rights.license is missing: bytes nobody may use are
bytes nobody will"`, and the bytes do not reach the store. A `dtc_kind` outside
the datamodel's acquisition axis is refused with the list of the kinds there
are. A technique or a software declared on a *retrieval* is refused, because
they say how the bytes were made and a download did not make them. A deposit
over 64 MiB in one piece is refused with the door that resumes
(`POST /v1/rooms/{room_id}/uploads`) named in the sentence.

**Who answers for publishing.** `who.responsible` is an ORCID iD **accredited on
this node** (`dev-stack/accredited.yaml`, `GET /v1/whoami`): a name the node does
not know is refused rather than written down. Left out, the depositor answers.

**A lot is one act.** `target.lot_id` joins a delivery already in the register,
and a lot whose kind is not this deposit's is refused with `409`: measured on 28
November 2026, the register merges that in silence, and a survey and a download
sent under one lot become, in the register, one survey. The same holds **by
name** (14 December 2026): files sent under one `target.lot_name` are one
acquisition, which is wanted, and a name that already designates a lot of
another kind is refused the same way — `409 "the lot named 'Scavo 2026' is a
'photo' and this deposit is a 'field_drawing': a lot is one act, …"`.

**An author without an ORCID is an author.** `who.author` alone, with no
`who.author_orcid`, is kept: the register writes the author by name, with no
identifier, and the answer says so in `warnings` —
`["author without ORCID: kept by name"]` — so that whoever deposits knows the
iD can still be added later (see «Correcting a story» below).

**Reading a story back**: `GET /v1/rooms/{room_id}/objects/{sha}/dtc` answers
with everything the node can say about one object — whether it holds the bytes,
their home, the register's slice about that digest, and the walk of what made it
and what it went on to make — so that a client does not have to join three
answers of its own. Told to the people of the room. A digest the node never saw
is not a `404`: it is an answer that says `held: false` and a walk that starts
nowhere, because «I do not know this file» and «this file has no story» are
different things. `stamp_ref` is null until a stamp has been deposited.

**The stamp that speaks for an object** — dissolved into the node's index,
byte for byte (MICRO-DTC1, 25 December 2026).
`POST /v1/rooms/{room_id}/objects/{sha}/stamp` takes a `.stamp.json` somebody
else emitted — EM Tools, 3DSC, the EMStudio bridge — and keeps **the bytes as
they arrived** in the stamp index (`app/stamp_index.py`): Postgres tables
`dtc_stamp` and `dtc_stamp_deposit` beside the documents, or a directory beside
the snapshots on a node without Postgres. Not in the bucket, and never
re-serialized: `stamp_ref` is the sha256 of the bytes received. The node does
not emit a stamp: emitting is the tool's act. Accepted **by digest**: a stamp
whose `self.digest` is not the object in the path is refused, so a typo in a
URL cannot file a statement against the wrong file. Editor or above.

* **Two stamps that contradict each other both stay** — no `409` any more. The
  answer says how many stamps the node keeps for those bytes (`stamps`) and
  whether they agree (`agree`, from `dtcstamp.compare_stamps`); nothing chooses.
* The same stamp again **from the same person through the same room** adds
  nothing (`bound: false`); from another person or another room it is one more
  deposit of the same stamp (who, when, room and road are kept per deposit).
* **A set's stamp** (`self.digest_covers: members`, a folder or a file set) is
  taken without an object of that digest — a set has no bytes of its own — and
  is linked to the members it names: `members_here` lists those this node
  holds, and when none is here the answer says so in `note`.
* The stamp may also travel **with the file**: `POST …/objects` takes an
  optional third part `stamp` (after `dtc` and `file`). It must speak for the
  bytes that arrived, or the deposit is refused before anything is stored; the
  answer carries the stamp's result under `stamp`.
* The stamp's `self.label` and `self.description` give the file its **title and
  description only where they are empty** (`filled` says what they filled). The
  stamp is a signed record and is never rewritten; the words a file is searched
  by live on its resource in the register (see the act `description` below).

**The stamps back out, identical**: `GET /v1/rooms/{room_id}/objects/{sha}/stamp`
answers with the stamp's bytes exactly as deposited (`application/json`,
`X-Stamp-Ref`). With **several** stamps it answers `300 Multiple Choices` and
the list: each stamp with its `address`
(`GET /v1/rooms/{room_id}/objects/{sha}/stamp/{stamp}`, the bytes of that one),
its deposits, and the `name` it takes beside the file by dtcstamp's rule —
`<file>.stamp.json` for the most recently deposited, `<file>.stamp.json.also-<h8>`
for the others, `<h8>` the first 8 hex digits of the sha256 of its bytes
(`?name=nord.png` gives the file's name; the digest otherwise). No stamp: `404`.
`POST /v1/rooms/{room_id}/stamps` with `{"digests": [...], "names": {digest:
name}}` gives a **zip** of them, named the same way; digests with no stamp are
counted in `X-Stamps-Absent`. **Who may read a stamp**: whoever may read the
story (a role in the room) **and** whoever the file's own gates let through —
under embargo the stamp follows the bytes; for a set, every member it names is
asked. In the zip, one refused digest refuses the request.

`GET …/objects/{sha}/dtc` carries the stamps too: `stamp_ref` (the main place,
the most recently deposited), `stamps` (all of them, oldest first, with their
deposits and addresses; each deposit says `via`, the road it came here by, and
`origin_via`, the road it **first** came by on whichever node — `upload`,
`migration`, … — or `null` when that is not known: a deposit written before
25 December 2026, or one from a node that does not send it; never inferred), `agree` and `disagreements`, `set_stamps` (the stamps
of sets that name this file) and `words_history` (who changed the file's title
or description, when, and the text before).

**The words a file is searched by**: the act `description` on
`POST /v1/corpus/append` — `{"act": "description", "checksum": "sha256:…",
"name": "…", "description": "…"}` — writes the title (`name`) and the
description of a file on its resource in the register, and keeps the history
(who, when, the text before). **One entry per digest**: changing it through one
room changes it for everybody who reads it; a study that wants words of its own
writes them in its own graph. **Who may**: editor or above in the file's home
room, whoever brought the bytes in, or one of its declared authors; the signer
is the token, never the body.

**The current words travel in the hints** (MICRO-DTC4, 25 December 2026). The
stamp keeps the words of the moment it was written, and it stays identical byte
for byte. When a file's current title or description differ from its stamp's,
they travel beside it in `<file>.hints.json` — the register dtcstamp already
has — under `described` = `{label, description, by, when}`: no new kind of
file. `by` is who wrote the words (as declared, when they came in hints) and
`when` the moment.

* **Out.** The zip of `POST /v1/rooms/{room_id}/stamps` adds `<name>.hints.json`
  **only when** the words differ from the main stamp's (the most recently
  deposited), or, for a file with no stamp, when it has words at all — never an
  empty file (`X-Hints` counts them). `GET …/objects/{sha}/stamp` says so with
  `Link: <…/hints>; rel="describedby"` and `X-Hints: <name>.hints.json` (in the
  `300` list: `hints`). `GET /v1/rooms/{room_id}/objects/{sha}/hints` gives the
  file itself, or `404` when the words are the stamp's. Same gates as the
  stamp. The node writes `seen: []`: its places are not the depositor's.
* **In.** `POST /v1/rooms/{room_id}/objects/{sha}/hints` (the body is the
  `.hints.json`), or an optional fourth part `hints` of `POST …/objects`.
  `described` changes the file's title and description **only if it is more
  recent** than the node's words (their last change in `words_history`) and
  only if the caller may change them (the rule of the act `description`);
  otherwise `applied: false` and `note` says why. Without `when` it is never
  more recent. The token signs; the author the hints declare is kept as
  declared (`declared_by`, `declared_at` in `words_history`). `seen` and
  `from` are read by nobody here and not kept. Hints that name another digest
  are refused (`422`; in a deposit, before anything is stored). Editor or
  above in the room to send them — **or whoever may change the file's words**
  (MICRO-DTC7): an author, whoever brought the bytes, an editor of its home
  room, with the same right as the act `description`, even without a role in
  the room. Without a role, **only the words**: on `POST …/hints` the body;
  on `POST …/objects` a `dtc` part naming bytes the node already holds
  (`object.sha256`) and the `hints` part, nothing else — no `file`, no
  `stamp`, and the record's acts are not written (the answer has `acts: {}`
  and a warning). Anything more, or a caller who may not change the words
  either, is `403`.

**Between two descriptions the more recent wins** (DTC4, confirmed by E.D. on
25 December 2026). It is the same rule on every road: hints that come back, a
delivery from a peer (`s3dgraphy.merge_corpus`, field by field on the
editorial clocks), the act `description` itself (it is always «now»). **The
limit is the clocks**: «more recent» compares the moment the words declare
(`when`, written by the machine that wrote them) with the node's last change
(the declared moment, or the server's clock). A laptop whose clock runs late
loses against words written after it on a node with the right time, and one
whose clock runs early wins against words written later. Nothing corrects a
clock here; the loser is not lost — it stays in `words_history` (and, after a
merge, in the merge's `conflicts`).

**Moving the stamps already in a bucket**: `scripts/migra_timbri_nell_indice.py`
reads the stamps an older node kept as objects (`data.dtc_stamp` on a resource),
dissolves them into the index, and **leaves the bytes in the bucket** until
rehydration has been proved on that node. Dry run unless `--apply`.

A story the node cannot read is `503` and says so: «I cannot read the register»
is not «there is nothing in the register», and a provenance panel that confuses
the two lies once a day.

**The shape, machine-readable**: `GET /v1/dtc/profile/em-bucket-dtc/1`, whose
list of acquisition kinds is read from the datamodel, so a kind added to the
vocabulary is offered the same day.

**The old door is deprecated.** `PUT /v1/rooms/{room_id}/asset` still works and
still takes bytes alone from anybody with a token, and now says so in its own
answer: `Deprecation: true`, a `Link` naming this route as its successor, and
`X-EM-Removed-In: 1.8`. Measured in versions and not in months, because a date
is a promise about calendars and a version is a promise about this software.

### A file too big for one request, and its story

Above 64 MiB this door refuses, because reading two gigabytes before saying no
is not saying no. The road then has **two halves, and both of them matter**:
sending the bytes and leaving the story. A refusal that named only the first
would hand somebody a node full of files nobody can account for.

```bash
# 1 · open the session: how big, what it is, and the digest you expect
curl -s -X POST -H "Authorization: Bearer $TOKEN" \
     -H 'Content-Type: application/json' \
     -d '{"size": 734003200, "media_type": "image/tiff", "sha256": "<hex>"}' \
     "$NODE/v1/rooms/scavo/uploads"

# 2 · send the pieces. After a cut, ask where the server is and resume there
curl -s -I -H "Authorization: Bearer $TOKEN" "$NODE/v1/rooms/scavo/uploads/$ID"
curl -s -X PATCH -H "Authorization: Bearer $TOKEN" \
     -H "Upload-Offset: 268435456" --data-binary @piece-2 \
     "$NODE/v1/rooms/scavo/uploads/$ID"

# 3 · the story, as the record ALONE, naming the bytes the node now holds
curl -s -X POST -H "Authorization: Bearer $TOKEN" \
     -H 'Content-Type: application/json' \
     -d '{"profile":"em-bucket-dtc/1","formalism":"dtc",
          "object":{"name":"ortofoto.tif","media_type":"image/tiff","sha256":"<hex>"},
          "who":{"author":"Anna Rossi","author_orcid":"0000-0002-1825-0097"},
          "source":{"dtc_kind":"ingest"},"rights":{"license":"CC-BY-4.0"},
          "target":{"room":"scavo","lot_name":"Volo del 12"}}' \
     "$NODE/v1/rooms/scavo/objects"
```

The third step leaves **the same acts** as a deposit made in one piece: the
file, whose it is and under which licence, and the lot that brought it in. The
answer carries `created: false`, because the bytes were already here and the
record is what was missing.

Nothing is stored until the last byte arrives and its digest checks out: a
mismatch discards the upload rather than keeping bytes that are not the file.
And a record naming bytes the node does not hold is a **404** — a record about
absent bytes describes nothing.

### Correcting a story

The register is one per node, and it is keyed on the file's checksum, not on
the room: a licence and an author belong to the file, wherever it was
deposited. Depositing the same bytes again does not rewrite what was said about
them. A story is corrected with an **act** — `POST /v1/corpus/append`, act
`attribution`, naming the checksum — and the act is signed by whoever makes it,
taken from the token: the correction is theirs, with its date, and the reader
can tell it from the first statement.

Each of `license`, `author`, `author_name` and `embargo` (with `reason`) says
one of three things. Left out, it is not touched. A value replaces what was
said. The empty string withdraws it. `author` is the ORCID; `author_name`
alone declares an author by name, without an identifier.

Here the licence of a photograph deposited as CC-BY-4.0, with Anna Rossi as its
author, is corrected by her, and the author becomes Enzo Cocca, who has no
ORCID. Really run on 14 December 2026:

```
POST /v1/corpus/append
Content-Type: application/json

{"act": "attribution",
 "checksum": "sha256:b3a602c4744da81cb6652e227e64f98b16399cdfcfce218a3157effd41fc6558",
 "license": "CC-BY-SA-4.0",
 "author_name": "Enzo Cocca"}
```

```json
{"act": "attribution",
 "report": {"resource_id": "1faa53bf-77e4-57c1-b59c-cd6f3bb73c23",
            "digest": "b3a602c4744da81cb6652e227e64f98b16399cdfcfce218a3157effd41fc6558",
            "attributor": "0000-0002-1825-0097",
            "at": "2026-12-14T14:54:43Z",
            "changed": {"author": "updated", "license": "updated"},
            "warnings": ["author without ORCID: kept by name"]},
 "version": "sha256:2f249f4b5058af635c3160f34e063658bbe48deb8ee0e8ba772c837de932e35e",
 "by": "0000-0002-1825-0097"}
```

`GET /v1/rooms/{room_id}/objects/{sha}/dtc` then tells the new story: the
licence node says `CC-BY-SA-4.0`, the author node is called «Enzo Cocca» and
carries no identifier, and both carry the new signature
(`attributed_by: "0000-0002-1825-0097"`, `attributed_at` the moment of the
correction). An author declared by name never keeps an earlier ORCID: that
would pin the new name on somebody else's identity. To withdraw the author
altogether, `"author_name": ""` (or `"author": ""`).

## Withdrawing a photograph sent by mistake

A photograph taken in the wrong place, or of the wrong thing, is withdrawn from
the room it was sent to: the fields are emptied, the node is removed, a
`retract_photo` is written into the DTC — all of that is ordinary work on the
graph, done through the socket by whoever is in the room. Then there are the
bytes, and the bytes are the part the client cannot decide alone.

```http
DELETE /v1/rooms/podere-sette-2026/asset/sha256:9f2c…
```

A photograph is addressed by its **content**, so the same picture sent to two
rooms of the same node is one object. A field client sees one room; withdrawing
the bytes because that room no longer wants them would take them from the other
one in silence. Counting the rooms is something only the node can do, so the
node counts and the node withdraws — a read the client then acts on would leave
the window between the question and the gesture open, and would put the
decision on the wrong side of the line.

The answer says what happened (`withdrawn`), who had sent the file
(`uploaded_by`), and until when it can be brought back (`purge_after`). A
digest that is still named — by this room, by another, or by the resident
corpus — comes back as `409` with the rooms in the message, and that message is
also the remedy: detach it there, which is a change to a graph and does not
touch the bytes, and ask again. Since 27 December 2026 (MICRO-LF2) a file is
also **protected** by every pinned version that cites it, and by every
automatic revision of a room written in the last 90 days: the `409` names which
version («the version «…» pinned in room … on …») or which revision, and until
when. Withdrawing a photograph nobody holds any more
is a `200` saying `withdrawn: false`, because it is a different piece of news
and not an error.

**Who may.** Editor or above in the room. The room's owner and its admins
withdraw anyone's photographs; an editor withdraws the ones they sent, which
the node knows because it records who uploaded a file.

**And the journal keeps what the room no longer says.** A room writes every
operation into its durable journal whole, content included, so a photograph
withdrawn from the document is still readable by anyone holding an old cursor
until that line falls out of the window of ten thousand. `POST
/v1/rooms/{room_id}/forget/{node_id}` closes that: it drops the journal's lines
about that node — its own operations and the edges with it at either end — and
moves the compaction mark forward, so whoever arrives with an older cursor
re-reads the document instead of replaying a journal with a hole in it.

It is asked for, never automatic. A node removed during ordinary work is
history that serves: the undo, the merge between two copies, understanding what
happened. Forgetting is a gesture. The node must already be out of the room
(the other order would leave a birth nobody can replay), and the same rule
about who may applies, read from the journal's own signatures — the only place
that name is still written once the document no longer has it.

**It does not remove for good.** The bytes go to the trash and come back from
it until the node empties it. A gesture made in the field, on a telephone with
the sun in one's eyes, should not be able to delete anything for real:
`DELETE /v1/admin/assets/{ref}` is where an operator does that, in two gestures.

## Pinned versions of a room

*MICRO-LF2, 27 Dec 2026.* A person who may write in a room **pins** the state
of now with a name — the name is required, a note is not — and the node keeps
who and when:

```http
POST /v1/rooms/scavo/versions
{"name": "Delivered to the superintendency", "note": "for the December report"}
```

The answer is the pinned version: `id`, `name`, `note`, `pinned_by`,
`pinned_at`, `revision` (the store's revision that had these bytes, when it is
known), `version` (the document's own version block), `sha256` and `bytes` of
the document, and `files`, how many files it cites.

**Its identity is the one of `s3dgraphy.container.pin_version`**: the
`content_digest` of the document (`sha256:<12 hex>` over the graphs and the
active graph — not the layout, not the presentation). The same content pinned
twice is the same version: the second call answers `already: true` with the
first name. What is kept is the room's own bytes, not a document rebuilt by the
library: the rebuild is not neutral on real rooms (measured on the 171 rooms of
the development node, 162 change content), and a pin of a document the room
never had would cite nothing.

| | who |
|---|---|
| `POST …/versions` — pin | editor and above |
| `GET …/versions` — the list, newest first, with `protect_days` | anybody with a role in the room |
| `GET …/versions/{pin}` — one, with the `digests` it cites | anybody with a role |
| `GET …/versions/{pin}/document` — opened **read-only**: `{room_id, read_only, role, version, doc}`, the document byte for byte | anybody with a role |
| `GET …/versions/{pin}/before-restore` — what a restore would find | anybody with a role |
| `POST …/versions/{pin}/restore` with `{"confirm_room_id": "scavo"}` | the room's admins and owner, the node's operator |
| `DELETE …/versions/{pin}` | the room's admins and owner, the node's operator |

The routes, in full:

```
POST   /v1/rooms/{room_id}/versions
GET    /v1/rooms/{room_id}/versions
GET    /v1/rooms/{room_id}/versions/{pin_id}
GET    /v1/rooms/{room_id}/versions/{pin_id}/document
GET    /v1/rooms/{room_id}/versions/{pin_id}/before-restore
POST   /v1/rooms/{room_id}/versions/{pin_id}/restore
DELETE /v1/rooms/{room_id}/versions/{pin_id}
GET    /v1/rooms/{room_id}/download
GET    /v1/rooms/{room_id}/versions/{pin_id}/download
POST   /v1/assets/held
```

**A restore is a new revision.** Nothing is deleted: the room's history stays.
With people inside it goes as the restore of DTC8: their working copy is
retired (it no longer saves), they hear `room_repaired` and are closed out with
`4409`, and opening the room again gives the restored version; what they had
not saved yet is lost with the old copy. The answer carries `revision`,
`sha256`, `retired_members`, `files` and `kept_closed`.

**The embargo is today's.** Opening a past version opens no file: files are
asked of the room (`GET …/asset/{ref}`), and the gate reads the document of
today. Restoring one makes it the document of today, so: a file under an
embargo running today that the version would leave open stays **closed** — in
the book of repairs, for everybody, until a person decides
(`POST …/repair/release`); and a study under embargo today restored to a
version that does not have it is refused with `409`, `code:
"embargo_would_lift"`.

**Before restoring**, `before-restore` lists the files the version cites:
`present`, `in_trash` (recoverable until `purge_after`: the restore takes them
back) and `missing`, with `counts`; and what today's embargo would keep closed
(`kept_closed`) or refuse (`study_would_lift`, `may_restore`).

**A pinned version protects its files for as long as it is kept**, and the
automatic revisions of a room protect theirs for 90 days
(`EM_REVISION_PROTECT_DAYS`): see *Withdrawing a photograph* below and
`docs/NODE-ADMIN-API.md`. When the room is deleted for good, its pinned
versions go with it.

### Taking a room or a version into a folder

```http
GET /v1/rooms/scavo/download
GET /v1/rooms/scavo/versions/sha256:6ac1e0b2f7d4/download
```

What `s3dgraphy.places.room_export` (MICRO-LF1) needs, in one answer, format
`em-room-download/1`: the document's address and `sha256`, and for every file
the document cites its fingerprint, `size`, `media_type`, the `names` the
document gives it, and its `state` for the person asking — `open` (with the
`url` through the room's gate), `withheld` (an embargo or the room's default),
`missing`, `in_trash` or `unread`. The gates are today's.

**Resumable without a session.** A file is named by its fingerprint: one
already there with that sha256 is done; one half-written continues with a
`Range` request on its url (`206`). The document of a pinned version never
changes. `…/versions/{pin}/document` has the shape of `GET …/document`
(`{…, "doc": …}`), so `room_export(fetch_document=…)` reads it as it is.

### «Which of these do you have?»

```http
POST /v1/assets/held
{"refs": ["sha256:9f2c…", "sha256:04ab…"]}
```

For EMStudio, which says in how many places each file is. Every digest passes
the three gates of `GET /v1/assets/{ref}`, read once for the whole list, and
the answer says no more than `HEAD /v1/assets/{ref}` would say file by file:
`held` (held and yours, with `size`, `media_type` and `verified_at`, when the
store check last read the bytes again and found them whole), `refused` (held,
and the gate refuses you: the 403), `missing` (the 404 — and a file in the
node's trash, which is not a place), `unread`, `invalid`. At most 2000 digests
in one question (`413` beyond). `POST /v1/admin/sync/held` is the question
between nodes, for operators, and passes through no gate.

## The next free number, kept aside

Decision of E.D., 30 November 2026. On an excavation the next number of a unit
is asked for out loud and written on a bag before anything is recorded, so two
people with two phones must not be given the same one. The node **proposes a
number and keeps it aside**; the unit is born later, when whoever is digging
confirms it — the server does not create units and does not write names.

`POST /v1/rooms/{room_id}/numbers` with `next`, `take` or `release`, and
`GET /v1/rooms/{room_id}/numbers` for what the room is holding. The same verb
is on the socket (`number`, with the frame `numbers`), because StratiField
speaks REST while EMStudio and Blender speak the wire. Editor or above to keep
a number; a reader sees the list.

Asking for the next free one, in a room whose area 1 already has US 2 and US 5:

```
POST /v1/rooms/saggio-iii/numbers
{"action": "next", "kind": "US", "area": "1"}
```

```json
{"ok": true, "changed": true,
 "reservation": {"kind": "US", "area": "1", "number": 6,
                 "person": "0000-0001-5109-3700",
                 "display": "0000-0001-5109-3700",
                 "since": 1796023020.08, "expires": 1796109420.08}}
```

**After the highest, not the first gap.** The gap between 2 and 5 stays a gap:
gaps are usually deliberate — numbers given on paper, units cancelled, series
reserved — and reusing one is the fastest way to have two things with the same
name in two notebooks. The count looks at the room's units **and** at the
reservations that are alive.

**A number that is already a unit answers with that unit**, which is more use
than a refusal:

```json
{"ok": false, "unit": "1.US5",
 "reason": "US 5 in area 1 is already a unit of this room (1.US5): ask for the
            next free number, or say another one"}
```

**The key is kind + number + area**: `1.US2` and `2.US2` are not in conflict,
and `kind` is read as a label, so the same door will serve finds, bags and
samples the day the datamodel has them.

**It lasts 24 hours and it is durable.** A number is asked for in the morning
and used in the afternoon, so the reservation does not expire in minutes like
the hold on a `.blend`; and it is written beside the access lists
(`EM_NUMBERS_DIR`, else beside the ACLs or the snapshots) rather than kept in
memory, because a number already written on a bag must not be given to somebody
else just because a process restarted.

**It consumes itself.** When a unit with that number is born in the room, the
reservation disappears at the next read: it has done its work, and keeping it
would be saying that one number is taken twice.

**On a field node without internet** the phones talk to the node over the local
network, so this works as it does anywhere. A phone that cannot reach the node
has no reservation to offer, and StratiField says so rather than guessing a
number.

## Placing a model: when a document becomes a representation model

A photogrammetric model that arrived without control points lands as a
**document** (the campaign document of its series): it is in the room, it is
not in the Space. It enters the Space as a representation model (RM) when
somebody places it and says, for each of the four components of the
placement, where it comes from. Whether that is enough is not decided here:
the judge is s3Dgraphy's `space_admission`, the same one EMStudio asks.

```http
POST /v1/rooms/podere-sette-2026/documents/<campaign document>/placement
{"components": {
   "scale":       {"origin": "prior", "sensor": "measured_distance",
                   "how": "tape between the two poles, 2.00 m"},
   "levelling":   {"origin": "prior", "sensor": "imu_gravity"},
   "orientation": {"origin": "arbitrary"},
   "position":    {"origin": "arbitrary"}},
 "transform": {"rotation": [[1,0,0],[0,1,0],[0,0,1]],
               "translation": [0, 0, 0], "scale": 0.5}}
```

* **The origins**: `prior` (a measure) or `arbitrary`. `control` is the
  engine's word (control points travel to `POST /v1/photogrammetry`). A
  component not said is «I don't know»; placing again inherits nothing.
* **What a `prior` rests on**: a `sensor`, or the person's words — `rests`
  `model` with `on` (the id of a model or survey already placed that it
  matches), or `rests` `known` / just `how`. A `prior` with neither is a 422.
  The words are kept in the transform's `description`, the same sentence
  EMStudio writes («placed by hand · scale: prior (measured_distance):
  «…»; …»).
* **The rule** (E.D., 26–27 Dec 2026): in a georeferenced study the four
  components measured; in a study that is not georeferenced, a local system —
  scale and levelling measured, orientation and position measured or declared
  `arbitrary`.

| What happens | Status | Written |
|---|---|---|
| admitted, no RM yet | 201 | the RM (`rm_id_for` the model), its epoch, the transform |
| admitted, the RM was there | 200 | the transform (the RM keeps its epoch unless `epoch` is given) |
| refused, no RM yet | 422 | nothing: the document stays a document |
| refused, the RM is in the Space | 409 | nothing — unless `leaves_view: true` (an RM already out of view needs no confirmation) |
| …with `leaves_view: true` | 200 | the transform only; the RM stays in the graph with its links and is no longer shown |

A refusal's body (`detail` on 422 and 409, the body itself on 200) carries
`verdict`, `system` (`georeferenced` / `local`), `state`, `epsg`, `missing`
(`[{component, origin, why}]`, origin `null` = not declared), `message` (the
judge's sentence) and `admission` (its whole answer). An admitted placement
says `rm_id`, `epoch_id`, `transform_id`, `placed` (four measured) or
`placement: local`, and who placed it and when (`placed_by`, `placed_at`: the
transform's birth stamps). The same placement written by EMStudio and by this
door is one RM and one transform; a placement identical to an earlier one,
while another is in force, is written as a copy born now
(`<rm>-registration-<n>`, `chosen_again: true`). An RM with no registration
transform at all (placed in Blender) is never judged.

## Carrying a trace from a photograph onto the model

Somebody photographed a layer and drew the outline of a unit on one of the
photographs. `POST /v1/projections` carries that outline onto the model and
onto the other photographs, and what comes back is a **proposal**: the region
as a `.ply`, its record (`em-region`), and one black and white mask for every
oriented photograph in which the region can be seen. Accepting it — and so
creating the extractor — stays a gesture of EMStudio, and this node writes
nothing into the room's graph while the proposal is only a proposal.

```http
POST /v1/projections
{"room_id": "podere-sette-2026",
 "reconstruction": "<the photogrammetry job that made the model>",
 "traces": ["region-of-us-1337-on-IMG_5115"],
 "unit": "US 1337",
 "params": {"vote": 0.5, "min_views": 3, "face_rule": "majority"}}
```

A Metashape project, or any model this node did not reconstruct, names the two
pieces outright instead: `mesh` (a bare mesh in the room's store, **not** a
Draco-compressed glb, whose face indices would not line up) and `cameras` (an
`em-camera-set`).

**Keep, discard, correct** is a new projection with `revises`, and nothing else:
the photographs a person kept or corrected come back in `masks`, pointing at a
black and white PNG in the store; the discarded ones stay out. There is no
approval state to keep in step — the history is the chain of projections.

Two rules decide the result, and both are worth knowing before reading one:

* **an empty mask is a vote against** — «I see that point, and it is outside».
  A photograph nobody has looked at belongs outside `masks`, not inside it
  empty: saying nothing is not saying no. Note what the default vote (0.5)
  means here: a tie survives — one photograph saying yes and one saying no
  leaves the point in. Whoever wants a single objection to remove a point
  raises `vote`. Measured on a built scene: three empty masks at `vote: 0.75`
  took a region from 23 857 faces to 1 454, and at 0.5 they took nothing.
* a mask **drawn by the model** is a consequence of the region, not evidence
  for it, so it votes only once a person has kept or corrected it.

**Which way is up.** A trace's points are fractions of the side (0–1) of the
photograph **as the engine received it**, which is the file on disk — not the
rotated view a phone shows. A photograph whose EXIF `Orientation` asks for a
quarter turn is therefore drawn on in the saved frame, and a client that shows
it upright must turn the points back before sending them. This is written from
the format, not from a measurement: every photograph of the campaign this was
built on was landscape.

The region's `area` comes back with `area_units`, and those units are the
model's own. A reconstruction made in `local` mode has an arbitrary scale — on
the campaign this was built against, one unit was about two metres — so that
number becomes square metres only once the model is registered against control
points.

**The masks the model draws are smaller than the photographs**, and say so.
`draw` casts a ray per pixel: a photograph of 4320 × 2880 costs about fifty
seconds without Embree — which has no package for Linux ARM, so neither a Mac
nor a Raspberry Pi has it — and eighteen of them cost a quarter of an hour. The
node therefore redraws to a long side of 1600 px by default
(`EM_PROJECTION_MASK_MAX_SIDE`, `0` for the photograph's own size). Every mask
carries its own `size`, the `of_size` of the photograph it comes from, and
`reduced`, so nothing has to be guessed before measuring on one.

`GET /v1/rooms/{room_id}/projections?unit=US%201337` is what StratiField and
EMStudio ask to find the proposals for a unit. It reads the node's own index
rather than the job registry, so it still answers after a restart; the answer
says, in `durable`, whether that index is a directory or only memory. The unit
is matched **as written**: «US 1337» and «us1337» are two strings, and deciding
here that they are the same thing would be deciding in place of whoever is
digging.

A node without the projection library answers `501` and says so. Projections
run **one at a time**: a projection is a process of its own — measured at
1.3 GB on a mesh of 2.4 million faces — and two at once on a field node is two
processes fighting over the memory.

## Which models this node offers

Decision of E.D., 30 November 2026. A node may be asked to translate a
sentence, to turn a dictation into a sheet, or to reason over a long text, and
the honest question is never «which model is this» but **where does what I am
saying go**.

**A sovereign model of StratiGraph is always used. An external one is not
prevented: it is signalled.** Sovereign means two things together: the weights
run on infrastructure the ecosystem governs — the person's own computer, the
field node, the institutional node, a partner's platform such as PSNC — **and**
the entry is in the list validated by whoever manages the models, with the
runtime it was validated with. Running locally is not enough, because the
practical risk of a local model is in the program around it and in the tools it
can reach. Anything else — a third party's service reached with a key, or an
entry nobody has validated — is offered just the same and signalled three
times: the person is told before the call, the product carries the model in its
DTC, and the call is counted.

Clients ask for a **role**, never for a name: translation, sheet and commands,
long reasoning, transcription, image reading. Which model covers a role here
and now is the node's business, and the node says it when asked.

The public face carries the roles alone:

```
GET /v1/node
```

```json
{"ai": {"offered": true,
        "roles": ["translation", "sheet_and_commands"],
        "external_offered": false}}
```

That is on purpose. The configuration of a field node's models is the business
of the people working on that excavation, so the names and the addresses are
behind the token:

```
GET /v1/models
```

```json
{"offered": true,
 "roles": ["translation", "sheet_and_commands"],
 "models": [
   {"id": "mistral-small:24b",
    "roles": ["sheet_and_commands", "translation"],
    "runs_at": "node", "sovereign": true, "provider": "ollama",
    "licence": "Apache-2.0",
    "validated_by": "0000-0002-5065-7970", "validated_on": "2026-11-30",
    "runtime": "ollama 0.12", "endpoint": ""},
   {"id": "ministral:8b", "roles": ["sheet_and_commands"],
    "runs_at": "local", "sovereign": false, "provider": "ollama",
    "licence": "Apache-2.0", "endpoint": ""}],
 "problems": [
   {"level": "warn", "code": "not-validated",
    "en": "ministral:8b runs on the ecosystem's own infrastructure but is not
           validated: it counts as external, so it is signalled."}]}
```

Abridged: every entry also carries `size_class`, `note` and `denied` (why a
decision keeps its family from ever being sovereign), the answer carries `file`
(filled for operators only), and every problem is said in Italian (`it`) as
well as in English.

`sovereign` is **derived and never written by hand**: not external, and
validated with its runtime. The address a model answers at, and the file the
list was read from, are shown to operators only. The keys of external services
live in the node's secrets — never in this answer, never in em.json, never in
the list, never in the logs.

**The list belongs to the node's manager**: `dev-stack/models.yaml`, named by
`EM_MODELS_FILE`, read the way the list of accredited people is read — a fixed
shape, and anything else refused with its line number. A node that declares no
list offers no model and says so, instead of guessing one. The catalogue of
what can be installed and measured stays where it is maintained,
`stx-engine/config/models.json`: two files with two jobs, joined by the `id`,
rather than one file in two copies that drift apart.

**The node trusts the list, and says when the list disagrees with itself.**
Whether a model runs on this side is a declaration by whoever keeps the list,
not something the server can verify — a private address can still lead to a
tunnel out. What the node can notice is a contradiction: an entry that says
`runs_at: node` and points at an address plainly on the open internet. That
comes back among the problems, with the sentence; nothing is blocked, because
the person who keeps the list knows things the server does not.

One family is excluded from the validated list by decision of 30 November 2026
(Qwen). An entry of that family is read — a node that will not start because
somebody wrote one line too many is worse than the problem it avoids — never
becomes sovereign, and is reported among the problems.

**The repertoire of spoken intentions and the languages of the commands** stay
with StratiField, where they are compiled. This door says what the node knows
of itself; the two join when the node exposes its MCP surface.

## Asking a model something

Decision of E.D., 30 November 2026, built the same day. A client asks the node
for a **role** — translation, sheet and commands, long reasoning,
transcription, image reading — and the node picks the model that covers it
here and now, **sovereign first**. Nobody has to know a model's name to use
one, and nobody has to guess where their sentence went.

```
POST /v1/ask
{"role": "translation", "text": "strato di terra bruna con inclusi di laterizio",
 "room": "saggio-iii"}
```

```json
{"answer": "a layer of brown earth with brick inclusions",
 "answered_by": {"id": "mistral-small:24b", "runs_at": "node",
                 "sovereign": true, "provider": "ollama"},
 "caveat": null,
 "role": "translation", "call_ref": "2026-11-30:9f2c1ab4de775031",
 "seconds": 1.84, "tokens": {"in": 23, "out": 11}}
```

**The answer always says who answered.** That is the half of the sovereignty
rule a client can act on: `sovereign: true` means nothing left the ecosystem,
and the id is what a person cites a year later when they ask where a sentence
came from.

A `room` is optional and is what makes the count readable per excavation.
Asking in a room's name takes a role in that room, and **a question never
opens a room**: a room that does not exist answers «there is no such room»,
the way the reads do.

**Counted always, limited rarely.** Every call is counted — by person, room,
model, role and standing — including the ones that fail, because a model that
did not answer is still a model somebody waited for. Counted even when every
model is local, because that is how a person knows how much they ask and how
the node's manager knows whether the node holds.

```
GET /v1/ask/usage
```

```json
{"day": "2026-11-30", "everybody": false,
 "rows": [{"person": "0000-0002-5065-7970", "room": "saggio-iii",
           "model": "mistral-small:24b", "role": "translation",
           "sovereign": true, "calls": 14, "failed": 1,
           "tokens_in": 412, "tokens_out": 230, "seconds": 23.8}],
 "store": "directory (beside the ACLs)"}
```

Everybody reads their own. An operator may ask for `everybody=true`, which is
the question «how much is this node asking, and how much of it leaves». The
count is one day at a time: today, or the `day` asked for.

A use that does not pass through the node — a stream of speech sent straight to
a transcription engine, which is not question and answer — is put in the same
count with `POST /v1/ask/usage` (`model`, `role`, `seconds`, and a `room` if
there is one). The model must be on this node's list and listed for that role,
and its standing is read from the list, never taken from the client.

**What is refused, and why.** A role the node knows nothing about is a 400
that lists the roles. A role with no model is a 503 saying so. A model named
by the client and absent from the node's list is a 400. A provider that does
not answer, or answers something that is not an OpenAI-compatible reply, is a
502 — and the call is counted all the same.

### When the model runs here but nobody has validated it

«Running locally is not enough» (E.D., 30 November 2026): a model that has not
been validated, with the program that runs it, is not sovereign. It answers
all the same, and the answer carries a `caveat` saying so — nothing left, and
nobody has checked this one — which is then written into the DTC of whatever
it produced and into the count. That wording belongs to a model whose weights
run on this node or on the person's own computer (`runs_at: local`, `node`);
for a partner's platform the sentence is a different one, below.

There is no gate here, and that is deliberate: the gate below exists for data
that leave, and a gate on every sentence of a field notebook would teach
people to click through gates, which is how a real warning stops working. A
sovereign model carries no caveat at all.

### When the model runs on a partner's platform

A model with `runs_at: partner` — an engine on PSNC's platform, say — runs on
infrastructure of the project rather than on this node. There is no gate,
because the text does not leave the project; but it does leave this node, and
the `caveat` says that in its own words: the text left here and stayed within
the project's infrastructure, and the model is not a sovereign one. If the
room holds material still under embargo, the sentence names who deposited it,
as the warning below does for a third party's service. A partner's model that
has been validated, with the program that runs it, is sovereign and carries no
sentence at all.

### When the model is somebody else's service

A sovereign model is used without ceremony: nothing leaves, and warning about
it every time would teach people to click through warnings. When the model
that covers a role is a **third party's service**, the node does not call it
yet. It answers **409** with what the person must be told:

```json
{"detail": {
  "message": "claude-sonnet is a third party's service (anthropic): what you
              send leaves the ecosystem and is read by whoever runs it. This
              room holds material still under embargo, deposited by Daniel
              Tejerina. Repeat the question with `accept_external: true` to
              go on",
  "warning": {"external": true, "model": "claude-sonnet",
              "provider": "anthropic", "room": "saggio-iii",
              "embargo_holders": ["Daniel Tejerina"],
              "sentence": "…the same words as `message`…"}}}
```

This is **not a refusal**: a yes is one field away, and repeating the question
with `accept_external: true` sends it. It is how the node can be sure the
person knew. The warning travels as a sentence and in pieces, so a client can
show the sentence or build its own dialog without parsing prose.

**Under embargo the warning is stronger.** When the question is asked in the
name of a room that still holds embargoed material, the sentence names **who
deposited it** — read from the room's own register, where the deposit door
wrote `rights.embargo_until` and the author. The person about to send that
material somewhere else deserves the name of the person whose work it is.

**A ceiling where the spending is real.** `EM_EXTERNAL_DAILY_MAX` caps how
many calls a day the node makes to one external model (off by default). Over
it, the answer is a 429 saying how many were made and that it starts again
tomorrow — and the refusal is counted too, because it is a thing that
happened. Local models have no ceiling: there is no spending to cap.

### A ceiling for one round of work

«For StratiMiner the ceiling is **per job**: before it starts, the switchboard
estimates the cost of the round and asks *shall I go on?*. A monthly budget is
a surprise that arrives on the wrong day» (E.D., 30 November 2026).

The estimate and the question belong to whoever knows the round and has the
person in front of them. What the node owes is the **fence**:

```
POST /v1/ask/jobs
{"name": "Spadzista — 2101 finds", "what": "mapping descriptors",
 "max_calls": 400, "max_tokens": 900000}
```

Then every call that names the job (`"job": "<id>"` on `POST /v1/ask`) counts
down against it, and the answer carries what is left. When the round has spent
what it had, the next call is refused with a sentence saying what the ceiling
was, what was spent, and that another job with a new ceiling opens if the
round is worth going on with — because «quota exceeded» tells nobody what to
do next. The refusal is counted like everything else.

A job is spent by the person who declared it. `GET /v1/ask/jobs` lists yours,
`GET /v1/ask/jobs/{id}` says what is left, `DELETE` closes it, and one nobody
closes expires by itself after a week. What a closed job spent stays in the
count: closing a fence does not unspend what went through it.

The node's daily ceiling on external services and a job's ceiling answer two
different questions — «how much leaves this node» and «how much does this
round spend» — so a call passes only if it passes both.

### The receipt, and the provenance of what a model made

Every call leaves a **receipt** in the node, and `POST /v1/ask` returns it as
`call_ref`. A file a model produced is deposited with it:

```
POST /v1/rooms/saggio-iii/objects      (multipart: dtc, then file)
{"profile": "em-bucket-dtc/1", …,
 "transformation": {"model_call": "2026-11-30:9f2c1ab4de775031"}}
```

The node then looks the receipt up **among its own** and writes the
provenance itself: an act of **derivation** whose tool is the model, and, in
the acquisition's facts, `model`, `model_runs_at`, `model_sovereign`,
`model_role`, `model_called_by`, `model_called_at` and the `model_call`. A
provenance a client could write freely is a provenance nobody can check, so
the node writes what it measured. A receipt it does not remember, or one made
by another person or in another room's name, is refused — and nothing enters
the store.

**The keys are the node's.** They are read from the node's secrets
(`EM_MODEL_KEY_<PROVIDER>`, the provider's name in upper case) and appear in
no answer, no error and no log. A person who wants to use their own model
opens their own client with their own key: the spending stays theirs, and the
node keeps nobody else's secrets.

## An assistant in the room: the node's MCP surface

Decision of E.D., 30 November 2026. An assistant — Claude, a local client with
a model of its own, a partner's agent — connects to the node and sees **the
rooms the person has a role in**, with the rights of that role, no more and no
less. It comes in with that person's Keycloak token, which is to say with
their ORCID: there is no service key, because an assistant acting in nobody's
name is a door without a name.

One route, `POST /v1/mcp`, speaking JSON-RPC 2.0. It reads the rooms, their
studies, what changed in them, and what the node can be asked of a model. It
writes through the tools below.

**A write is born as a proposal.** An intelligence that writes into the graph
of a live excavation is useful and dangerous at once, so `propose_operations`
does not touch the study: it leaves the operations waiting beside the room,
and somebody who works there confirms them with one gesture. It is the same
principle as the number the node keeps aside — the machine says it, whoever is
digging confirms it.

```
POST /v1/mcp
{"jsonrpc": "2.0", "id": 7, "method": "tools/call",
 "params": {"name": "propose_operations",
            "arguments": {"room": "saggio-iii", "model": "mistral-small:24b",
                          "operations": [{"op": "add_node", "id": "US1",
                                          "node_type": "US", "name": "US1"}]}}}
```

The answer says, in as many words, that nothing changed in the study and that
somebody in the room confirms. The proposals are visible to everybody working
in the room, inside the surface (`list_proposals`) and outside it
(`GET /v1/rooms/{id}/proposals`), so EMStudio and the node's own pages can
show them. A proposal is confirmed once, and one nobody confirms expires on
its own after a week.

**When it is written**, the operation goes the way every other write goes —
the same function the REST door uses — and carries three things: the **author
taken from the token** (an author nobody verified is not an author, so a
client declaring one is ignored), **`via: mcp`**, and **the model the client
declared**. A year later, somebody rereading the story of a unit can see that
this relation was written by them, by the hand of an assistant, with that
model.

**Direct writing is a room's own decision.** Where the people of an excavation
have decided that an assistant may write straight into their study, whoever
manages the room turns it on with `PUT /v1/rooms/{id}/mcp` (`{"direct":
true}`) and `apply_operations` writes at once. Off is the default; asked
without it, `apply_operations` answers with what to do instead rather than
with an error.

**The field tools.** Since 13 December 2026 the surface also offers the typed
tools of the field — `create_unit`, `describe_unit`, `add_relation`,
`record_measurement`, `attach_file` and the others — read from the phrasebook
of stratigraph-templates, with a risk class and a sentence to read back. They
always propose; delicate operations are never written directly and are
confirmed with an explicit gesture; an operation that came from a recording
carries its `provenance` (sent as the `source` argument, written under a word
of its own, so that an edge keeps the `source` that says where it starts). All of it is in [The field tools on the node's MCP
surface](MCP.md).

**What it does not do.** It does not plan and it does not interpret: the verbs
are the room's, the same ones the socket accepts. It does not deposit files —
the bucket has its own door — and it adds no third way into the graph: the two
ways in are still two, and a test counts them.

## Opening a room in a tool without signing in again

Decision of E.D., 11 December 2026 (PT30). Somebody reading a room's page has
already signed in: their identity was verified by the realm a moment ago, on
that very machine. Clicking «Open with EMStudio» and signing in all over again
inside the application is friction, and the obvious shortcut — putting the
token in the link — is the one thing not to do: a token in a link survives in
the browser's history, in the proxy's log and in the clipboard of whoever
copies the address for a colleague, and it is good for every room.

A **ticket** is the alternative. It is not a credential: on its own it opens
nothing, because it has to be exchanged on the node that issued it.

    POST /v1/rooms/{room_id}/handoff-ticket      (a role in that room)
    → {"ticket": "…", "expires_in": 60}

The page asks for it **on the click**, never while drawing itself: a ticket in
the HTML is a ticket in the cache. It lives one minute, it is good once, and it
is good for that room only. The node keeps the digest, never the ticket.

    POST /v1/handoff/redeem        {"ticket": "…", "room": "…"}
    → 200 {"access_token": "…", "token_type": "Bearer",
           "expires_in": 600, "orcid": "…", "name": "…"}
    → 410  expired, already spent, or unknown
    → 403  a good ticket spent on another room (it is not burned)

The redemption is public, because whoever calls it has no token yet — that is
the whole point — and the ticket travels in the **body**, so the access log
never sees it. An unknown ticket answers **410 and never 404**: a client reads
404/405/501 as «this node does not know about tickets» and falls back to the
node's sign-in without saying anything, which for an expired ticket would be a
lie.

What comes back is a **session token of the node**: opaque, kept beside the
tickets, good for ten minutes, for that room. `/v1/whoami` says
`auth_mode: "handoff"` and names the node in `attested_by`, so nothing
pretends it was an ordinary sign-in. When it expires the tool asks for the
node's sign-in as it always has.

### The session lasts while you work, up to eight hours

Decision of E.D., 30 December 2026 (built 1 January 2027). Until then the
session did not renew, and whoever came in through «Open with EMStudio» read
«access expired · sign in again» ten minutes later, in the middle of working.

Now **the room's door renews it** while the person is connected to that room
and still has a role there, in steps of ten minutes, up to **eight hours from
the redemption**. Nothing changes in the token itself: it is the same string,
and its expiry moves on the node, so REST calls made with it live as long as
the connection does.

- **Connected** means the application is sending frames on the room's
  WebSocket. The `still_here` heartbeat (every ten seconds) is enough; a
  socket that is open but silent (a frozen tab) renews nothing.
- **A step** is asked when less than five minutes are left, and it re-reads
  the room's permissions first. After a step the session is good for ten
  minutes from that moment, never more, so a person who closes the room leaves
  at most ten minutes of live token behind. Whoever comes back the next day
  comes in through a ticket or the sign-in, as before.
- **A role withdrawn** in the meantime gets no further step: the session ends
  at its current expiry, and the connection closes with the usual
  `denied` + 4401 at the next write.
- **The ceiling** is `handoff_tickets.SESSION_MAX_SECONDS` (eight hours), next
  to its reason and the date of the decision. At the ceiling the session ends
  as any other, with the same sentence.
- **An expired session is never reopened**: a frame that arrives after the
  expiry does not renew it.

The page needs to know, because a tool computes the token's life from
`expires_in` and would otherwise say «expired» by its own clock:

    host_info.session         (only for a session born from a ticket; null otherwise)
      {"renews": true, "step": 600, "until": <epoch seconds>, "expires_in": <seconds>}

    session_renewed           (frame, to that connection, after each step)
      {"expires_in": <seconds>, "until": <epoch seconds>}

`capabilities.handoff_renewal: true` in `GET /v1/health`. The connection
ticket (`POST /v1/rooms/{id}/ws-ticket`, below) asked with a session token
born from «Open with…» still opens the room, and the renewal works on that
connection too: the ticket carries the session's claims whole.

It is deliberately not a JWT signed by the node: the node's key is Ed25519
while the token verifier accepts only RS\* and ES\*, and teaching it a new
algorithm means touching the guard against algorithm confusion — the last place
to touch. Keycloak's token exchange (RFC 8693) was the other road, and it wants
a confidential client configured on every node, field nodes included. The
reasoning is written in `app/handoff_tickets.py`.

## Opening the room's connection without a token in the address

1 January 2027, asked by the EMStudio chat. A browser cannot send headers when
it opens a WebSocket, so a page used to put its token in the address:
`/v1/rooms/{room_id}/ws?token=…`. An address is written down. Measured on the
dev stack with a fake token: the node wrote it whole in its own log, on
uvicorn's line `"WebSocket /v1/rooms/…/ws?token=…" [accepted]`, and Chrome
printed it whole in the console when the connection could not be opened. The
node no longer writes it (see the end of this section), but a proxy or a
browser console is not ours to clean. So the page now asks for a **ticket**
with the token in a header, and puts only the ticket in the address.

**Is it there?** The node says so in two places, and a page that sees neither
keeps using `?token=`, which stays open:

    GET /v1/health   → "capabilities": {…, "ws_ticket": true, …}
    host_info        → {…, "ws_ticket": true, …}

**The whole round**, in order:

    1.  POST /v1/rooms/{room_id}/ws-ticket
        Authorization: Bearer <access token>
        (no body)

        → 200 {"ticket": "<43 url-safe characters>", "expires_in": 30}
        → 401  no token, or a token the node refuses (the usual sentence)
        → 403  a node session token (from «Open with…») born for another room

    2.  GET wss://<node>/v1/rooms/{room_id}/ws?ticket=<ticket>[&since=<iso>]
        (the WebSocket; `since` as before)

        → the join as always: host_info, snapshot, presence, …
        → close 4401 "token refused: this ticket is expired, already used
                      or for another room"
        → and every other close the door already had (4403 not a member,
          4403 creating needs the editor profile, 4410 in the trash), decided
          as before, because the ticket says WHO and the door still says
          WHETHER

What the ticket is, exactly:

- **Good once.** The door spends it before anything else. A second socket with
  the same ticket is closed with 4401, even while the first is still open.
  Two opens at the same instant: one enters.
- **Thirty seconds.** Between the POST and the open there is one line of the
  page's code, not a human click; thirty seconds cover a slow field network
  and one retry, and stay shorter than the «Open with…» ticket (sixty), which
  opens more. Ask for it right before opening, and ask again for every
  reconnection: a ticket is not kept.
- **This room only.** Spent on another room it closes with the same 4401 and
  the same sentence. Expired, already used, another room, never existed: one
  sentence for the four, so nobody guessing learns which tickets existed. The
  remedy is the same in every case: ask for a new one.
- **It does not lengthen the token.** The ticket carries the claims the node
  verified at step 1, **including the original token's `exp`**. If the token
  expires in the seconds between the POST and the open, the ticket is refused
  as the token would be. If it expires later, the session follows the rule it
  has always had: the next write is `denied` («your token has expired…») and
  the socket closes with 4401. Renew the token, ask for a new ticket, enter
  again.
- **A ticket present and refused never falls back** to a `?token=` or an
  `Authorization` sent alongside it: the 4401 is final for that attempt.
- **Its own register.** This ticket cannot be redeemed at `/v1/handoff/redeem`
  (410), and an «Open with…» ticket does not open the socket (4401). The node
  keeps the digest, never the ticket; a restart forgets them all.
- **Nobody is let in by the POST.** It is given to anyone holding a valid
  token, because entering a room that does not exist yet is creating it, and
  that question, with the role, belongs to the door. Asking it twice would be
  two copies of one rule.

A page written for both kinds of node:

    if (health.capabilities?.ws_ticket) {
      const r = await fetch(`${base}/v1/rooms/${room}/ws-ticket`,
                            {method: "POST", headers: {Authorization: `Bearer ${token}`}});
      const {ticket} = await r.json();
      ws = new WebSocket(`${wsBase}/v1/rooms/${room}/ws?ticket=${encodeURIComponent(ticket)}`);
    } else {
      ws = new WebSocket(`${wsBase}/v1/rooms/${room}/ws?token=${encodeURIComponent(token)}`);
    }

A native client (EM-tools, a script) that sends `Authorization: Bearer` on the
WebSocket handshake needs none of this: the header never reaches an address.

**The old door stays open** while old pages are in use: `?token=` and
`Authorization` are accepted as before. When to close `?token=` is a decision
of E.D.'s, not of this change.

**Nothing secret in the node's log**, for the old address too. `token=`,
`ticket=` and `access_token=` in any address the node logs (the WebSocket line
on `uvicorn.error`, the request line on `uvicorn.access`) are written as
`token=<hidden>`: the parameter stays, so the line still says how somebody
came in, and the value goes. Measured on a real uvicorn started as the
Dockerfile starts it (`tests/test_il_biglietto_del_collegamento.py`). The dev
stack's Caddy writes no access log (its Caddyfile has no `log` directive), so
there was nothing to blank there; a deployment that turns Caddy's access log
on must filter `request>uri` itself.

## The files you may read, and the search by their descriptors

MICRO-DTC2, 25 December 2026. A person sees **everything on this node they may
read** — not only the files of one room — and looks for it by what the
descriptors say; then parks it on the shelf and drags it into a scene (EMStudio).

    GET /v1/me/files?q=pod%20nord&kind=photo&limit=50
    GET /v1/rooms/{room_id}/files?q=…           (the same list, inside a room)

**Who may see what is decided by the gates that exist**, at every request, never
by an index: the three gates of `GET /v1/rooms/{room_id}/asset/{ref}` in the same
order — an embargo stated by any room (editor and above pass), the register's
rights, the room's default (D-C: the participants of the file's home, whoever
brought it, its declared authors, or anybody once a licence is declared). So:

* **a file you may not read does not appear and is not counted**, not even in
  the totals;
* **the exception**: a file under embargo that a room of yours cites appears
  *closed* (`may_open: false`) with its `embargo` date — your room's document
  already names it;
* what a row says about **units, documents, sites and studies comes only from
  the rooms you can read**; nobody else's room is named, by a row, a total or a
  `matched`;
* a file in the bin is not offered; a stamp whose file this node does not know
  is not a file;
* a room (or the register) whose document will not read **silences** the files
  only it could vouch for: `complete: false`, a `note`, and `unread_rooms` names
  those of *your* rooms. The gate is fail-closed, so one unreadable room can
  silence many files — the same 503 `GET …/asset/{ref}` would give. That 503
  names no room: it says *«This node is repairing its data: the file is here,
  try again later»* (and the same in Italian), with `Retry-After`. The
  operator gets the room's name at the first failed read (see «A room that does
  not read» in `docs/NODE-ADMIN-API.md`), and `GET /v1/health` reports
  `room_reads` as `degraded`, with a count and no names. The repair of the
  room (`GET /v1/rooms/{room_id}/repair`, then `…/repair/preview` and
  `…/repair/apply`, for the operator and the room's managers) is described in
  «Repairing a room» in `docs/NODE-ADMIN-API.md`. A file whose rights a repair
  lost answers the same 503 until a person opens it again
  (`POST /v1/rooms/{room_id}/repair/release`); the operator lists them at
  `GET /v1/admin/repairs`. Since MICRO-DTC8 so does a file whose rights do not
  read in a document that reads (an embargo node without an id, an
  `has_embargo` edge that reaches nothing…): see «An embargo that does not
  read» in `docs/NODE-ADMIN-API.md`.

**A room that does not open says so** (MICRO-DTC8). Opening a room whose
document cannot be opened at all gives a signal of its own, distinct from the
network and from permissions: on the WebSocket a `room_unreadable` frame
(`may_repair`, and `repair` — the route of the diagnosis — for the node's
operator and the room's managers) and the close code **`4503`**; on HTTP a
**`503`** with `X-EM-Room-Unreadable: true` and `"code": "room_unreadable"`.
Somebody with no grant in the room hears what they would hear at any closed
door. A room that opens with an open fault says it in `host_info.room_fault`.
A repair or a restore of the room while you are in it closes you out with
`4409` after a `room_repaired` frame: open the room again.

**Every 5xx carries a case number** (MICRO-DTC8): `X-EM-Problem: P-1A2B3C4D`,
and, for an error nobody expected (`500`), `problem` in the body. It is the
entry of the problem in the node's register (`GET /v1/admin/problems/{case}`,
for the node's operator): give it to whoever looks after the node.

**A tool's own errors, with the person's consent** (MICRO-DTC9). `GET
/v1/health` → `tool_errors` says whether this node receives them and for how
long it keeps them:

```json
"tool_errors": {"receives": true, "keep_days": 30,
                "report": "/v1/problems/report", "withdraw": "/v1/problems/consent",
                "fields": ["error", "trace", "version", "system", "gesture", "tool"],
                "consent": "required", "max_bytes": 65536,
                "per_person": 30, "per_node": 600, "window_seconds": 600,
                "why_not": ""}
```

(and `capabilities.tool_errors`). `receives` is `false` when the node's operator
switched them off (`why_not: "switched off"`) or when the node has no sign-in
(dev-no-auth: nobody could take their reports back). A tool asks the person
only when it is `true`.

`POST /v1/problems/report` (signed-in person; `202`):

```json
{"consent": {"given": true, "at": "2026-12-26T08:41:00+01:00"},
 "tool": "EMStudio", "version": "1.6.0-dev.140", "system": "macOS 15.2 arm64",
 "gesture": "export.paradata", "error": "TypeError: x is undefined",
 "trace": "at f (graph.ts:1:2) …"}
```

→ `{"problem": "P-1A2B3C4D", "kept": true, "keep_days": 30}`. Without
`consent`, or with `given` not `true`, or with no date (or one in the future):
**`403`, nothing kept**. Only the six fields are kept; **any other field is
dropped unread**. `error` is required (`400`). Disk paths, addresses (URLs,
IP), long opaque strings, tokens and e-mail addresses become `<path>`,
`<address>`, `<token>`, `<secret>`, `<email>` — the last piece of a path stays
only when it is a code file (`<path>/export.py`, `<address>/bundle.js:812:33`).
Over `max_bytes`: `413`; over the limits per person or per node in the window:
`429` with `Retry-After`. Both keep nothing. `404` when `receives` is false,
`401` without a person.

`DELETE /v1/problems/consent` (signed-in person; `200`) takes the consent back:
every report this person's tools sent to this node is deleted, written or still
queued → `{"withdrawn": true, "deleted": 2}`. It answers also when the node no
longer receives reports.

The room's route needs a role in the room (403 otherwise) and lists what its
graph cites plus what was brought into it (`asset_homes`), each file still
through its own gates with the room as the door.

**The search.** `q`: every word must be found, accents and case ignored, also
as the start of a word (`pod` finds «Pòdere»). It looks in the title, the
description, the file name, the units and documents that cite the file, the site
(the graph's name) and the study (the room's title), the authors, the software
and technique from the stamps, and the kind of acquisition. Each row says where
it found the words: `matched: ["title", "unit"]`. Filters: `kind` (`model`,
`photo`, `document`, `data`, `other`), `room`, `site`, `author` (an iD or words of
a name), `license`, `date_from`/`date_to` (`YYYY-MM-DD`), `without_description=true`
(what still needs describing). Orders: `sort=relevance` (the default with `q`),
`date` (the default without; newest first), `name`, `size`, each with its natural
direction and `order=asc|desc` to turn it. `limit` (1–500, 50 by default) and an
opaque `cursor` that continues the list it came from: keyed on the order and the
digest, so a file added between two pages neither repeats nor hides a row; a
cursor from another question is a 400.

    {"scope": "me", "q": "pod nord", "terms": ["pod", "nord"],
     "sort": "relevance", "order": "desc", "limit": 50,
     "total": 1, "open": 1, "closed": 0,
     "by_kind": {"photo": 1}, "by_room": {"scavo": 1},
     "files": [{"digest": "sha256:…", "title": "Pòdere nord",
                "description": "Fronte nord, muro di cinta", "filename": "nord.png",
                "kind": "photo", "media_type": "image/png", "size": 4194304,
                "date": "2026-05-02T10:00:00Z", "home": "scavo",
                "study": "Scavo", "site": "Podere Sette", "rooms": ["scavo"],
                "units": [{"room": "scavo", "id": "us101", "name": "US 101"}],
                "documents": [{"room": "scavo", "id": "d1", "name": "Rilievo di campagna"}],
                "authors": [], "license": null, "embargo": null,
                "stamps": 1, "stamps_agree": null, "software": ["Metashape"],
                "technique": "fotogrammetria", "acquisition": "photo",
                "here": true, "may_open": true,
                "matched": ["title", "description", "filename"], "score": 18}],
     "next_cursor": null, "complete": true, "unread_rooms": [], "note": "",
     "index": {"archive": "postgres (file_index, file_index_source)", "refreshed": {…}},
     "took_ms": 41, "taken_at": "…"}

`totals` are of the whole answer (every page); `by_room` names only rooms you
can read. `here` (the bytes are on this node) and a missing size are asked of the
store for the page only; a closed row has `here: null`. `home` is the room the
bytes live in (F1), said on an open row as `X-EM-Home-Room` already says it.

**The index is derived** (`app/files_index.py`): one row per source and digest
(`room:<id>`, `@register`, `@stamps`, `@homes`), in Postgres (`file_index`,
`file_index_source`, created with `CREATE … IF NOT EXISTS`) when the documents
live there, in memory otherwise. It is rewritten when a room's revision or
title, the register, a stamp or a home changes, and can be rebuilt from zero; it
holds words to search and show, never a verdict.

### Using a file in another room: how many could not read it

A file has one home (3 October 2026). Before it goes into a scene of another
room, a client asks:

    GET /v1/rooms/{room_id}/files/{sha}/readers
    → {"room_id": "insieme", "ref": "sha256:…", "home": "altra",
       "home_is_here": false, "cited_here": true,
       "participants": 2, "cannot_read": 1, "groups_not_counted": 0,
       "note": "1 of the 2 participants of insieme could not open this file from here: it lives in another room (altra)"}

A number, never a name: each named participant (owner, members, members of the
granted groups) is judged by the same gates, with the role read and never
claimed. It warns; it does not refuse (E.D., 25 December: putting a model of
another site into one's own is a mistake one has the right to make). A digest
that the room does not cite and that the caller may not read is a 404.

### An address that expires

    POST /v1/rooms/{room_id}/objects/{sha}/address    {"seconds": 300}
    → {"ref": "sha256:…", "url": "https://bucket…?X-Amz-…", "signed_by": "store",
       "expires_in": 300, "expires_at": "…", "size": 812345678,
       "threshold": 33554432, "reason": ""}

On the model of `POST …/recordings/{sha}/address`: signed by the object store,
for minutes (60–900 seconds), so the bytes do not pass through the node — only
for a file **open** to the caller through the full gate, **big**
(`EM_SIGNED_ADDRESS_MIN_BYTES`, 32 MiB by default) and **never under an
embargo** (a signed address cannot be taken back). Otherwise the answer is the
node's own route, `signed_by: "node"`, with `reason` saying why (small, embargo,
a store that does not sign); a caller the gates refuse gets their 403.

### The public address of an asset

    GET  /v1/assets/sha256:<hex>
    HEAD /v1/assets/sha256:<hex>
    → the bytes (200), or one range of them (206), with the headers of the room
      route: ETag, Accept-Ranges, X-EM-Home-Room, X-EM-License, X-EM-Embargo,
      X-EM-Author

The node's address of a file, not the object store's (MICRO-DTC3, 25 December
2026): no room in the path, so a graph that cites it keeps working when the
bytes change bucket. **The same gate as `GET /v1/rooms/{room_id}/asset/{ref}`**,
asked of every room that holds the digest, as «my files» asks it:

* an embargo stated in any room that cites the file refuses whoever is not
  editor or above **there** (403, with the date); the resident corpus is asked
  the same;
* a licence declared anywhere publishes the bytes to any token;
* otherwise the caller must be a participant of the file's home room, or have
  brought the bytes, or be named as their author;
* bytes with no home known and cited by nobody: the room route lets the door's
  participants in, because the door is the only home anybody can name; here no
  door is named, so only a licence, an author or the depositor opens them.

HEAD, one `Range` interval (206), out of the file (416 with `Content-Range:
bytes */<size>`) and `If-Range` behave exactly as on the room route, and the
gates run before the range is looked at. No token → 401; bytes this node does
not hold → 404; not a `sha256:` reference → 400.

### A file on its way (E.D., 27 Dec 2026)

A room delivered «graph only» (policy 4) cites bytes that are still at the
node that sent it. Asking for them, on this route or on the room route, is
still a **404** — the bytes are not here, and the status code does not lie —
but the body says what is happening, with a field a tool can read without
reading the sentence:

    404 {"detail": "sha256:… is on its way, not lost: the room «scavo-2027» cites
                    it and its bytes are still at «pi-campo» (room «podere-sette»
                    there) since 2026-12-27T03:51:12Z. They arrive with the next
                    full delivery; ask again then",
         "state": "in_transit",
         "room": "scavo-2027",
         "home": {"node": "pi-campo", "room": "podere-sette",
                  "since": "2026-12-27T03:51:12Z"}}

`room` is the room here that waits for the bytes; `home` is where they live now
(`home.room` may be `null` when the sender did not say). HEAD has no body: the
same in `X-EM-State: in_transit`, `X-EM-From-Node`, `X-EM-From-Room`,
`X-EM-Since`. It is told to whoever has a role in the waiting room (on
`/v1/assets/{ref}`, in any of the rooms that wait for it); anybody else, and
every file that is really missing, withheld or in the trash, gets the 404 of
always, `{"detail": "no asset sha256:…"}`. When the bytes arrive the mark goes
by itself and the file is served.

## What a room needs, and what this node holds

`GET /v1/rooms/{room_id}/inventory` answers both halves of one question. It
lists every asset the room's graph cites, in digest order, and says for each
whether this node holds the bytes, how large they are and what they are.

    {"room_id": "scavo-2026", "cited": 412, "here": 404, "absent": 8,
     "bytes_here": 18233491022,
     "assets": [{"ref": "sha256:…", "here": true, "size": 4194304,
                 "media_type": "image/jpeg"}, …],
     "taken_at": "…"}

The door is the room's, at any role — the same as `GET …/document`, because
these digests are the ones the document already cites, and a caller who can
read the document learns nothing new here. What it saves is the reading: on a
field link, fetching a whole em.json to find out which bytes are in play costs
megabytes where this costs kilobytes.

`here: false` does not mean lost. It means absent from THIS node, and a file
may legitimately live on the other one — a graph that cites bytes kept in
another room holds a reference to them. What is really lost is what neither
node holds, and only the comparison of the two inventories can say so.

That comparison is the other route, `POST /v1/admin/sync/held`: a peer sends a
list of digests and the node answers which of them it holds.

    POST /v1/admin/sync/held     {"refs": ["sha256:…", "sha256:…"]}
    → {"held": ["sha256:…"], "missing": ["sha256:…"], "asked": 2}

It answers about possession and nothing else — not which room, not who brought
the file in, not what is inside it — and it can only be asked by somebody who
already knows the digest, which means having the bytes or having read a
document that cites them. It stays behind the operators' door all the same,
because it is a question between nodes rather than between people. At most
2000 digests in one question; more are refused with a sentence that says to
ask in pages.

Asking is idempotent and leaves no state, and that is the whole design: after
an interruption you ask again instead of consulting a transfer log, because a
transfer log is a second place where the truth is written and one day it says
a file is safe when it is not. The name of the content is the content.

### The plan, which moves nothing

`GET /v1/rooms/{room_id}/sync-plan?peer=<name>` puts the two halves together:
it takes this room's inventory, asks the named peer which of those digests it
holds, and returns the four families with the cost of the work.

    {"room_id": "scavo-2026", "peer": "cnr", "peer_reached": true, "cited": 412,
     "to_send": ["sha256:…"], "to_ask": [], "nowhere": ["sha256:…"],
     "both": [...], "bytes_to_send": 4183448576, "why": "", "taken_at": "…"}

Looking before moving is the point. A synchronisation that simply starts is
judged by what it leaves behind, while a plan can be read when it still costs
nothing — and the decision it supports is the one that matters on a field link:
now, tonight, or the graph only.

`nowhere` is the family worth opening the page for: digests the room cites and
neither node holds. That is not a transfer fault but a room talking about bytes
that are gone, and a synchronisation that ignored it would copy everything
correctly and leave a falsehood standing.

The door is the room's, at any role. The caller chooses *which* of the
operator's peers to question, never where to go: the addresses are the
operator's to write, and a name that is not among them takes the node nowhere.

A peer that does not answer leaves `peer_reached: false` and a sentence in
`why`, with the families empty — because a silent peer is not a peer that holds
nothing, and inventing an empty inventory for it would propose sending it
everything.

### How one node knocks at another

`POST /v1/admin/sync/held` is for a person at the console. A node asking the
same question has nobody to carry the request and nobody to type a password,
and keeping another node's token in this node's configuration would mean
holding somebody else's secret. So a node speaks with the key it already has:
`POST /v1/sync/ask` takes the same question inside an envelope signed with the
node's Ed25519 key, and accepts it only when the name it declares is on this
node's trust list with that key — the same mechanism as the people packages,
with a different word inside the envelope. The route sits outside `/admin`
deliberately: the door *is* the signature, and putting it behind the operators
as well would ask for two things from a caller who has one.

Since 25 December 2026 (MICRO-DTC5) the same question can carry `stamps`
(pairs `[digest, stamp_sha256]`) and `words` (digests): the answer then adds
`stamps` — the ones kept here, each with the `[room, by]` of its deposits —
and `words` — per digest, the keys of the history entries kept here. A stamp
is sent only when it is missing there, or carries a deposit the peer has not
heard of; delivering again adds nothing. An older node ignores the two keys
and its answer has no `stamps`: the driver then keeps the stamps home, goes on
with files, register and room, and says how many stayed (`stamps.left_home`).

Since 28 December 2026 (MICRO «un solo posto per fare coppia») the question can
carry `space: true`, and the answer then adds `space` — how much room this node
has for files, **measured here**: `{known, where, free, total, why}`. A
directory store is measured on its disk; a bucket is `known: false` with the
reason, unless the operator declares a path on the bucket's disk
(`EM_ASSET_DISK`). The test knock asks it (`POST /v1/admin/peers/{name}/knock`),
and its answer carries `space` (the peer's, or `known: false` «its version is
older than this question»), `space_here` (this node's) and `speed` — the most
recent transfer of at least a megabyte with that peer, either way, since this
process started (`{bytes_per_second, bytes, seconds, at, room, direction}`), or
`null`: the console's estimate before a first descent says the time is not known
rather than invent one.

Replaying a signed envelope is not defended against, and the reason is worth
saying: sending the same question twice returns the same answer about a
possession the sender already knew. Nothing moves and nothing is learnt. The
delivery doors below do not need one either: a delivery orders nothing, it
carries content that verifies itself.

### The delivery: bytes, then corpus, then the graph (24 Dec 2026)

`POST /v1/rooms/{room_id}/sync?peer=<name>` delivers a room to a peer now
(trigger policy 2, by hand; for whoever manages the room, or an operator). It
asks the peer what it holds, sends the stamps the peer lacks (the `stamps`
part of the report), then the difference **smallest file first**, then
the corpus section of those files, then the room's graph — and asks again, so
`plan_after.to_send` is what the peer says is still missing, not what this
node believes it sent. Run again after a failure, it resumes from the
difference: there is no register of transfers to consult.

The peer receives on three doors signed like `/v1/sync/ask`:

* `POST /v1/sync/bytes` — the signed envelope in the `X-EM-Envelope` header
  (base64 of its JSON) names the room, the digest and the size; the body is
  the bytes, stored only if they hash to that digest. A digest already held
  answers `stored: false` and touches nothing. Still served, for a sender
  older than 28 Dec 2026.
* **The big files, in pieces and resumed inside the file** (28 Dec 2026).
  Two doors that imitate the room's resumable uploads, with the digest in
  place of an upload id and the signature in place of a token:
  * `POST /v1/sync/bytes/offset` — a signed envelope
    (`stratigraph-sync-bytes-offset`: `room`, `ref`, `size`, `media_type`)
    asks «how far have you got with this file?». Answer `{ref, held, offset,
    size, keeps_days}`: `held: true` when the file is here (nothing to send),
    otherwise `offset`, the bytes of that digest already on this node's disk.
    A half file declared with another size is dropped (offset 0).
  * `PATCH /v1/sync/bytes` — the envelope (`stratigraph-sync-bytes-piece`,
    the same fields plus `offset`) in `X-EM-Envelope`, `Upload-Offset` (if
    sent) equal to it, the body the bytes from `offset`. Not where this node
    is → **409** with the true offset (body and `Upload-Offset`); another
    piece of the same file still being written → **409** with `busy: true`;
    past the declared size → **413**, and nothing past it touches the disk;
    no byte for `EM_SYNC_SILENCE` seconds (120) → **408**, and what arrived
    stays. The piece that completes the file: the sha256 of the WHOLE file is
    checked (**422** and the half file discarded if it is not the digest),
    then stored and its home recorded — `{stored: true, complete: true}`.
  * The half file lives beside the upload sessions (`EM_UPLOAD_DIR`) as
    `sync-<hex>.part`. It is kept **`EM_SYNC_PARTIAL_DAYS` days after its
    last byte** — by default 7 on an institutional (or undeclared) node and 2
    on a field or personal one, which live on small disks; `keeps_days` in the
    answer says which. The receiver itself cleans it, twice over: every
    question and every piece first drops the half files older than that, and
    a background round does the same without anybody knocking (the first five
    minutes after start, then every hour; `EM_SYNC_PARTIAL_SWEEP=0` turns it
    off). A half file a piece is writing is never dropped.
  * The sender (`peers.Transport.send_file`, used by the driver when the
    source can `read_range`) sends a file **smaller than one piece (64 MiB)
    whole, streamed, through `POST /v1/sync/bytes`** — one request per photo,
    as before, and a cut costs at most that file. From 64 MiB up it asks
    first, then sends pieces of 64 MiB read
    from the asset home in slices of 4 MiB: **the whole file is never in
    memory** (measured on 28 Dec 2026: 7 GB, sender RSS between 103 and
    112 MB). Its timeout is the **silence of the line** (`EM_SYNC_SILENCE`,
    120 s without a byte), not the length of the transfer; the answer to the
    last piece, while the peer hashes and stores, may take five minutes plus a
    second per 10 MB.
  * A peer older than these doors answers 404 to the question: the file goes
    to it **whole, streamed**, through `POST /v1/sync/bytes` (which checks the
    digest), and the report says so (`resumable: false`, `old_peer`): a cut
    line starts that file again from zero. A peer that knows the question
    but answers 405 to the piece stops the file with a sentence, nothing
    written.
  * The report of a round has `large`: one line per file of 64 MiB or more,
    with `size`, `arrived`, `resumed_from` (the offset this round started
    from, `null` from zero), `done`, `resumable`, `seconds` and, when not
    done, `why`. A failed file in `failed` carries `arrived` and
    `resumed_from` too.
* `POST /v1/sync/corpus` — the corpus section with rights and provenance,
  merged like `POST /v1/corpus/merge`. The original attributor is kept
  (measured: `tests/test_il_merge_non_riattribuisce.py`). The same door takes
  the **stamps** (25 Dec 2026, MICRO-DTC5): a `stamps` section beside the
  register — per stamp the bytes in base64, `digest`, `stamp_sha256`, `covers`
  and its deposits (`room`, `by`, `at`, `via`, `origin_via`) — with `words` (the history of
  a resource's title and description, entry by entry) and `room`. An envelope
  may carry the register, the stamps, or both; the driver sends the stamps in
  an envelope of their own **before the bytes**. Stamps are never merged: each
  goes to the index as it came, one deposit per original deposit, with
  `via: sync:<node>` and the original `origin_via` kept as it came (MICRO-DTC7;
  a peer that does not send it gives `null`, «not known»); a stamp whose object is not here yet is accepted and
  waits. The whole section is checked first: a stamp that is not the sha256 it
  declares, or that speaks of another digest, refuses the envelope (422) and
  nothing is filed. A register still carrying `data.dtc_stamp` links (a peer
  older than the stamp index) has those stamps taken from the bucket, like the
  migration (`links` in the answer).
* `POST /v1/sync/room` — the room's em.json container. **Refused (409) while it
  cites bytes this node lacks** that the sender did not declare `absent` (the
  *nowhere* family): bytes first is enforced here. A new room is born with its
  title, containers, owner and members; an existing one is merged node by node
  with the library's CRDT and keeps its own owner and roles. A room with
  somebody connected is not merged (409, try again), and a room that is in
  this node's trash is refused (409) until it is restored here.

  **The absences travel** (1 Jan 2027). The envelope's `acl` is `{"owner",
  "members": {orcid: role}, "removed": {orcid: {"at", "by"}}}`: `removed` names
  who was taken out of the room on the sending node (never somebody who is in
  it). The receiving node fills presences as before — an owner when it has
  none, a member it gives no role — and marks each such grant as come from
  the sender. A person in `removed` is taken out here **only when their grant
  here came from that same node with a delivery and nobody here touched it
  since**; a person the receiving node added on its own is never named by the
  sender and stays, and a person named whose grant here is this node's own
  (given here, or arrived before 1 Jan 2027, when nothing recorded where a
  grant came from) stays too and is reported. A person taken out on the
  receiving node does not come back with a fill. The answer says it in
  `people`: `{"added": [orcid], "taken_out": [orcid], "kept": [{"orcid",
  "why"}], "not_readded": [orcid]}`. A sender older than this sends no
  `removed`, and then nobody is taken out: nobody knows.

  **The roles follow** (1 Jan 2027, E.D.: «aggiornare i ruoli
  sull'istituzionale se sul campo vengono modificati»). Measured before: a
  role changed on the sending node (editor → viewer, or the other way) stayed
  as it was here, and `people` said nothing. Now a member whose role here
  arrived from that same node, and that nobody here touched since, takes the
  role the sender declares — up or down — and `people.role_changed` lists it:
  `[{"orcid", "before", "after"}]`. The rule of provenance is the one of the
  absences: a role given here (by a manager of the room, or by an invitation
  of this node, `POST /v1/join`) or of before 1 Jan 2027 is not touched, and
  goes into `kept` with `role_here` and `role_there` beside `why`. The owner
  never changes; a person taken out here does not come back through a role
  change (`not_readded`).

* `POST /v1/sync/access` (1 Jan 2027) — **the access lane**: the people of
  one or more rooms and nothing else, `{"rooms": [{"room", "acl": {"owner",
  "members", "removed"}}]}` (the same `acl` as the room's envelope; at most
  500 rooms, else **413**), signed with the word `stratigraph-sync-access`.
  **It goes first**: the driver sends it at the start of every round, before
  the question about the bytes, in every mode including `graph`, and the
  automatic round sends it even outside the window, when nothing else leaves
  (its rows then say `mode: "access"`). Three things set it apart from the
  room's door: it is **not refused when somebody is in the room** (a role
  taken away must count above all while the person works: every write
  re-reads the role, and the session of «Open with EMStudio» is renewed only
  while the person still has one); it **creates no room** — a room that is not
  here answers `{"room", "taken": false, "missing": true, "why"}`, and arrives
  with its people through the room's delivery; and it merges with **the same
  rule** (`_merge_people`), so the answer per room is `{"room", "taken": true,
  "changed", "people"}` with the `people` above. The same signature, trust
  list and end of campaign as the other doors. The room's envelope keeps
  carrying the people too: the merge is idempotent, and a peer older than the
  lane (404) receives them that way — the driver's report says so in
  `access.old_peer`. A lane that does not pass does not stop the round.

`GET`/`PUT /v1/admin/sync/auto` (operators) is policy 1: `{"enabled": true,
"peer": "cnr", "rooms": ["scavo-2026"], "every": 300}` knocks every `every`
seconds (never fewer than 30) and delivers when the peer answers; `"enabled": false` switches it off
from the next round. Off by default. The policy file says what to do, never
what was done.

### Graph only, and the window (27 Dec 2026, policies 4 and 3)

**`mode=graph`** — `POST /v1/rooms/{room_id}/sync?peer=<name>&mode=graph`
delivers the stamps, the corpus section and the room, and **no bytes**. The
files the peer lacks are neither hidden nor declared gone: the room envelope
carries them as `in_transit`, each with the home its bytes have on the sending
node (`asset_homes`) — `[{"ref": "sha256:…", "home": "podere-sette-2026",
"size": 6012345, "media_type": "image/jpeg"}]`. The receiving door accepts a
room that cites them **without the 409**, counts them (`"in_transit": 21` in
its answer, beside `absent`) and marks each one in transit for that room, with
the sending node's name taken from the signature and the home it was told — a
node name and a room, never an address. A digest the room cites that is
neither here, nor `absent`, nor `in_transit` is still refused: the door is
not opened, it is given a third word. The report says `"mode": "graph"` and
lists `in_transit`; to a receiver older than this, the room is refused with
«bytes first» and the report adds that the peer needs the full delivery.

The marks **close by themselves**: the bytes door clears a digest's mark when
the bytes arrive (or are already there), a later room delivery clears those
whose bytes are here or which the sender now declares `absent`, and every
reader asks the store first. The next full round asks for the difference as
always — the files in transit are exactly that difference — so there is no
register of transfers here either. The signed question (`POST /v1/sync/ask`)
answers `awaited`: of the missing digests, those a room of this node holds in
transit. The plan (`GET …/sync-plan`) shows the new list as `in_transit`,
**beside** the four families, which stay a partition: a file in transit is
still `to_send` for whoever must send it (and `to_ask` for whoever waits), so
`plan_after.to_send` does not fall to zero for a delivery that carried no
bytes. The delivery report counts `in_transit` in `plan_before` and
`plan_after`. `GET /v1/rooms/{room_id}/inventory` gives each absent row its
mark (`"in_transit": {"node": "campo", "home": "podere-sette-2026", "since":
"…"}`) and counts them (`in_transit`): absent here, not missing.

**The window** — `PUT /v1/admin/sync/auto` takes, beside the rooms,

    "window": {"from": "22:00", "to": "06:00", "tz": "Europe/Rome", "outside": "graph"}

The hours are the **field's**, because the line that counts is the site's: the
time zone is declared. Without `tz`, or with one this node does not know, the
window is **refused with 422 and nothing is written** (E.D., 27 Dec 2026): the
node does not guess the hour from the server's clock, and a window without its
zone would leave every round sending everything — the traffic the operator
wanted to avoid, found three days later on the bill. The sentence says how to
write it (`"tz": "Europe/Rome"`, an IANA name). A window written before this
rule (or by hand in `sync-auto.json`) still reads as **off**, with
`window.on: false` and its sentence in `window.why`, and does not stop anybody
from switching the round off. A window that crosses
midnight (`from` after `to`) is the ordinary case; `from` is included and `to`
excluded. Outside the window a round does `outside: "nothing"` (the default:
that is what a window is) or `"graph"` (policy 4) — «graph only by day,
everything at night». Hours that are not `HH:MM`, `from` equal to `to`, or an
unknown `outside` answer 422 and write nothing. `window` omitted keeps the one
written; `{}` or `null` removes it.

`GET` and `PUT` answer, beside the policy, `next_round` (`at` in UTC,
`at_field` at the field's hour, `does`: `all`, `graph` or `nothing`) and
`next_in_window` (the first round that falls inside the window), so an
operator sees what will happen without waiting; `loop_running` says whether
this process runs the round at all (`EM_SYNC_AUTO_LOOP=0`: no).

**The clock of the field** (28 Dec 2026, `app/clock.py`). The window reads
this node's system clock, and on a dig that clock is whatever it was: nobody
corrects it without a network, and a Raspberry Pi without a backup battery
wakes up at the hour it was switched off. So the clock is treated as a
**declared frame of reference**, not as the truth. Every signed question to a
peer (`POST /v1/sync/ask`: the knock, and the first question of every round)
comes back with the peer's time — `now` in the answer, to the millisecond,
from this version; the HTTP `Date` header, to the second, from any version —
and the node writes how far off its own clock was (`offset_seconds`, positive
when this node is ahead), with what uncertainty (half the trip, plus half a
second from `Date`) and when, in `<registro>/clock.json`. No daemon, no NTP,
and the system clock is never touched: the node measures and declares.

A measurement stops counting when the machine has restarted since
(`boot_id`); a clock moved by hand without a restart is detected against
`CLOCK_BOOTTIME` and the measurement is **reprojected** across the move; the
uncertainty grows by 5 s per day of age. The frame — `clock: {node, now, tz,
known, against, offset_seconds, uncertainty_seconds, measured_at, how,
age_seconds, moved_seconds, reliable, limit_seconds, words, why}` — is in the
node's card (`GET /v1/node`, without the envelopes heard from other nodes),
in `GET`/`PUT /v1/admin/sync/auto`, in the knock's answer and in every round's
report (`SyncRunOut.clock`). `known: false` is a good answer: it says the
clock has never been compared, and nothing is made up.

**The window gives way to an uncertain clock.** When the clock is not known,
or offset plus uncertainty exceed **ten minutes**, the window is set aside and
the automatic round sends everything: `next_round.window_set_aside` says why,
and each report of that round carries `window: {set_aside: true, why}`. Of
the two mistakes, sending on a good line when it should not have is the cheap
one. `first_rounds: {peer: at}` says the first round in which each peer
answered; the field's page offers the window only after it.

The signed door also **hears** the asker's clock: the `made_at` of its
envelope, minus the time it arrived, is written as `heard` (the asker's
declaration, with an unknown one-way trip inside: indicative only).

**First the light (policy 5): not for now** (E.D., 25 Dec 2026). The node does
not create derivatives inside a room; the files still leave smallest first,
which is a sort, not a hook to switch off.

Where the other node lives is a separate register from who it is
(`GET`/`PUT`/`DELETE /v1/admin/peers/{name}`). Trust says *who*: a name and a
public key, which a manager checks once by its fingerprint. The peer record
says *where*, and a manager writes it — no message can change it underneath. An
address is an http(s) base with no query and no fragment, so that nobody is
tempted to hide a token in it, and one is accepted only for a node already
trusted: a road to a node whose key is unknown is a road to whoever answers
there. Withdrawing trust closes the road in the same moment, without anybody
having to tidy a second file.

With the address goes, when needed, the **root certificate** to verify the peer
with (`ca`, in PEM). This is not a special case: a field network has no public
domain, so every node signs with its own certificate authority (D4.2 §6.5), and
two nodes that really talk to each other are almost always two authorities.
Measured between a Mac field node and a Raspberry Pi institutional node on 20
December 2026: the plan answered `CERTIFICATE_VERIFY_FAILED`, and the only
remedy was editing the trust store inside the container by hand, which the next
rebuild erases. Omit it and the system's trust store is used, which is right for
a node with a public name. Turning verification off is the road not taken: the
signed envelope says who *asks*, while the channel protects what the peer
*answers*, and a forged answer about which digests are missing is a
synchronisation that quietly leaves a file behind.

The listing says whether a root was declared and never echoes it back. The TLS
context is built per call and from the declared root, so an operator who
corrects a certificate sees it take effect at once rather than after a restart
nobody mentioned. And the knock happens **even when there is nothing to ask**:
a room with no files used to return «peer reached» without anybody having
spoken to anybody, which on that same bench made empty rooms look healthy while
the channel was broken. One empty question costs a round trip and turns
«reached» from an assumption into a measurement.

### The pull: the field calls, and takes (27 Dec 2026)

The four doors above are all **push**: whoever has the data calls. A field
node has no address and no resolvable name, so the institutional node cannot
call it; the field calls, and since 27 Dec 2026 it **takes in the same call**.
A field that accepted a twinning ticket (`docs/NODE-ADMIN-API.md`, «Twinning a
field node») runs, for each room of its ticket, the push as before and then the
pull from `POST /v1/sync/pull` on the institutional node, a signed envelope
(`stratigraph-sync-pull`) with a `step`:

* `access` (1 Jan 2027) — **the first step**, before the plan: the room's
  people alone, `{"acl": {"owner", "members", "removed"}}`, or `{"missing":
  true, "why"}` when the room is not on the institutional node (never a 404,
  and the room is not opened). The field merges it with the same rule as a
  delivery and reports it in `pull.access`; a room not yet on the field is
  said there (`missing`) and not created — it comes with the pull. A node
  older than this answers 400, and the people come with the room as before;
* `plan` — every file the room cites, with `size`, `media_type`, `home` and a
  `state`: `open` (the field may take it), `withheld` with `why`, `missing`
  (not on the institutional node either) or `unread`;
* `stamps` — `refs` and what the field holds of their stamps (`held`, the
  shape of `stamp_index.held`) and of their words' history (`words`): the
  stamps it lacks, a hundred at a time (`more`);
* `bytes` — one `ref`: the raw bytes (the field checks them against the
  digest), `403` for a file not given. Since 28 Dec 2026 **streamed** from the
  asset home 4 MiB at a time (`read_range`): the institutional node never holds
  the file;
* `piece` (28 Dec 2026) — one `ref`, `offset`, `length`: the bytes
  `[offset, offset+length)`, streamed the same way, with `X-EM-Size` (the whole
  file) and `X-EM-Offset`. Outside the file → **416** (with its size); more
  than 256 MiB in one piece → **413**; a file not given → **403**, as for
  `bytes`. A node older than this answers **400** («a pull step is one of…»);
* `corpus` — `refs`: the corpus section of the open ones;
* `room` — the room record (title, containers, owner and members, the
  document) with `absent` for the files the institutional node lacks too.

Every answer but the bytes is a signed envelope (`stratigraph-sync-pulled`)
addressed to the caller, opened on the field with the key it trusts under the
name it CALLED (`transfer.opened_from`). **What may be taken is decided by the
institutional node**: only the rooms of the field's ticket (`403` otherwise);
in them, a file kept closed by a repair or in the trash is withheld; an
embargo stated by a room not on the ticket withholds it; a licence said
anywhere opens it; otherwise its one home decides — a home on the ticket (or
none recorded) opens it, a home in another room withholds it. An embargo stated
by an assigned room does not keep the file at the centre: the room goes to the
field with its people, and the field's own gate applies that embargo to
persons there.

The field writes what it takes as a delivery that came in: the bytes with
their home in the room, the stamps through the index (`via: sync:<peer>`), the
corpus by the same merge, the room by the same door code (a file withheld is
excused from «bytes first»; with `mode=graph` the files are not taken and are
marked in transit, home at the centre). The delivery report gains a `pull`
part — `{reached, done, why, plan, taken, bytes_taken, already_here, failed,
withheld, missing_there, in_transit, stamps, corpus, room, seconds}` — and a
`push_skipped` sentence when the room was not on the field yet. **A pull that
fails does not change `done`**, which is the push's. No register: run again,
the plan is asked again and only the difference comes.

**The big files come down like they go up** (28 Dec 2026, MICRO «il ritiro dei
file grandi»). The field takes a file smaller than one piece (64 MiB) whole,
streamed to its disk, through `bytes` — one request per photo. From 64 MiB up
it looks at its OWN half file first (the offset is local: the half file is on
the field's disk) and asks the rest with `piece`, 64 MiB a request, written in
slices of 4 MiB: **the whole file is never in memory on either side**
(measured on 28 Dec 2026 with 7 GB: see the CHANGELOG). The half file is the
same `sync-<hex>.part` a delivery that comes in writes, declared `via: pull`:
it survives a restart, the same window (`EM_SYNC_PARTIAL_DAYS`, by kind of
node) and the same background round clean it, and one being written is never
dropped. At the end the sha256 of the whole file (a file that is not the
digest is discarded) and the asset home, by a rename on a directory store.
The timeout is the silence of the line (`EM_SYNC_SILENCE`). The `pull` part of
the report says it with the words of the push: `large` (one line per file from
64 MiB up: `ref, size, arrived, resumed_from, done, resumable, seconds`, and
`why` when it did not finish), `failed` with `arrived` and `resumed_from`.
**An institutional node older than this** answers 400 to `piece`: the file
comes whole, streamed to the field's disk, through `bytes` (resumable: false),
and `old_peer` says so in a sentence.

## What class of machine this node runs on (29 Dec 2026)

A node looks at the machine it runs on, runs a short voice test, and says what
class it is: **`C`** (an NVIDIA GPU: near-immediate voice, live captions, the
dictated diary), **`B`** (a strong CPU or Apple Silicon: comfortable spoken
commands, no diary), **`A`** (a small CPU-only machine, *estimated*, to be
measured) or **`below_a`** (the node works, the voice stays off). The
thresholds live in one place, `app/node_class.py`, copied from the field node
chat's table of 29 December 2026 with its date; they are provisional.

```
GET /v1/node/class                      public
→ {"class": "B", "basis": "probe", "provisional": false, "could_be": null,
   "commands": "rec", "voice": true, "streaming": false, "diary": false,
   "local_model": null, "probe_seconds": 3.55,
   "probe_at": "2026-12-29T11:02:41+00:00", "wsl": false,
   "thresholds": "2026-12-29-provvisorie"}
```

The same object is the `node_class` field of the node's card (`GET /v1/node`),
so a client reads it with the card it already asks for. **It is the shape
StratiField reads to choose the command mode by itself**:

| field | values | what it means |
|---|---|---|
| `class` | `below_a` · `A` · `B` · `C` | the class |
| `basis` | `probe` · `requirements` · `minimum` | measured here by the voice test; from the requirements only (the test is missing, the page says why); below the minimum requirements (the test would not change it) |
| `provisional` | bool | true when the test is missing, or the class is A (estimated thresholds) |
| `could_be` | a class or `null` | without the test, the class the node could be if what it could not read (a GPU inside a container) is there |
| `commands` | `off` · `rec` · `both` | the command mode: `off` no voice, `rec` the whole audio at Stop, `both` live captions plus the text to confirm (a GPU) |
| `voice`, `streaming`, `diary` | bool | spoken commands, live captions, dictated offline diary |
| `local_model` | bool or `null` | a language model on the node; `null` = not yet measured on this class |
| `probe_seconds`, `probe_at` | number, ISO time, or `null` | the voice test's median time from Stop to text, and when, **on this machine** |
| `wsl` | bool or `null` | Windows with WSL: the class stands, but after a restart the node comes back only when somebody signs in |
| `thresholds` | string | which table the class was decided with |

`null` for `wsl` means it could not be read. An empty `node_class` (`{}`) in the
card means the reading failed: the card stays up, and the client keeps its own
default.

**How the class is decided.** Below any of the minimum requirements (8 GB of
memory, 4 cores, 40 GB free) the answer is `below_a` at once. Otherwise, with a
voice test taken on this machine, the class is the lower of the two: the one
its time reaches (C within 1 s, B within 4 s, A within 8 s) and the one the
requirements allow — a requirement the node could not read does not stop it,
because the test measures exactly what that requirement was for. Without a
test, the class is the highest whose requirements were all read and met.
Memory is the memory the node can use: inside a container, its cgroup limit
when there is one.

**For operators.**

```
GET  /v1/admin/node-class               the machine, the verdict, the test
POST /v1/admin/node-class/probe         run the voice test again → 202
```

The first returns the machine as the node reads it — processor and cores,
memory of the machine and of the container kept apart, NVIDIA GPU and its
memory, free space for files, architecture, container, WSL, the diary models —
with `unknown`, the list of what could not be read and why; every requirement
of every class with what was found; the test with its files and times, the
date and the machine it was taken on (`probe_is_here`); `notes` in Italian and
English; `card`, the public shape. The second starts the test in the
background and answers at once (`started: false` when one is already
running); `running` on the first says it is still going.

**The voice test** sends three or four fixed recordings to ARC's streaming
engine in `rec` mode — the whole audio in one message, as StratiField sends a
command — and times each answer from the moment the audio leaves. It runs a
minute after start-up (`EM_NODE_CLASS_PROBE_DELAY`), only when there is no test
for this machine yet, retries every half hour while the engine does not answer,
and never delays or prevents start-up (`EM_NODE_CLASS_PROBE=0` switches it off).
Settings: `EM_ARC_STREAM_URL` and `EM_ARC_TOKEN` (falling back to StratiField's
`EM_STRATIFIELD_ARC_STREAM_URL` and `EM_STRATIFIELD_ARC_TOKEN` when the server
sees them), `EM_NODE_CLASS_SAMPLES` (a folder of 16 kHz mono 16-bit WAV files,
the first four by name), `EM_NODE_CLASS_LANGUAGE` (`it`),
`EM_NODE_CLASS_MODELS_DIR` (the diary models' folder, mounted read-only, to say
whether they are there). The recordings are not in this repository, which is
public. The test measures the engine **the node uses**: whether that engine
runs on a GPU is ARC's configuration, not the node's.

## The voice recordings the node keeps (29 Dec 2026)

Decision of E.D., 29 December 2026: for the phase of the European project —
about the next eighteen months — the node keeps the audio of what is said to
the microphone, **commands included**, to see where the voice tools go wrong
and improve them. This replaces the rule of 28 December that commands were
flying copies.

**Beside the rooms, never inside one.** A command's audio is a fact about the
tool, not about the excavation: the same reasoning as the phrasebook feedback.
The archive lives in its own namespace of the bucket (`voice-archive/…`, or a
folder on a field node), never among the assets' digests, so its purge cannot
touch a room's diary even when the bytes are the same.

The shape is the one StratiField proposed on 29 December
(`stratigraph-stratifield/docs/VOICE-ARCHIVE-CONTRACT.md`), adopted with two
corrections: the deposit has **no room in its path**, and the `proposals` ids
are dropped on arrival — both would tie a voice back to a room and to whoever
confirmed there.

```
POST /v1/voice/archive        multipart: audio (the file), meta (a JSON string)
meta = {"mode": "command", "heard": "crea l'unità 2041 nell'area bisaggio 4",
        "text": "crea l'unità 2041 nell'area B, saggio 4",
        "phrase": "F01.create_unit.it.3", "path": "rules", "outcome": "corrected",
        "engine": "arc-asr", "language": "it", "recorded_at": "2026-12-29T10:14:03Z",
        "seconds": 3.84, "disclaimer_version": "draft-2026-12-29", "interpreter": "node"}
→ 201 {"kept": true, "id": "va-20261229T101403Z-…", "expires": "2028-12-29",
       "expires_at": "2028-12-29T10:14:03Z", "speaker": "spk-…", …}
→ 403 consent withdrawn · 409 the node's archive is off · 413 too big
PATCH /v1/voice/archive/{id}     {"transcript": "…", "outcome": "confirmed"}
```

The raw audio as the body, with the same facts in the query (`kind`,
`transcript`, `final_text`, `phrase`, `outcome`, `engine`, `language`,
`recorded_at`, `media_type`), is accepted too.

The two switches are read **at every recording, before the body**: the
node's, `PUT /v1/admin/voice-archive {"enabled": false}`, which stops keeping
for everybody (409); and the person's consent, `PUT /v1/me/voice-consent
{"consent": false, "disclaimer_version": "…"}` (403). Both are on by default
for the project phase; a person who never said anything counts as
`consent_default`. `GET /v1/me/voice-consent` answers `{consent, default, said,
changed_at, disclaimer_version}` and how many of the person's recordings the
node holds (`kept`). `PATCH` completes an entry later (the diary's transcript,
a command's outcome), by the same speaker or an operator.

**Pseudonymous, not anonymous.** No ORCID, no name, no room enters the
archive. The entry carries `speaker`, an HMAC of the iD with a secret kept in
the node's register and never in the bucket: the same voice gives the same
code on this node, another node gives another. A voice identifies who
speaks, so these data are pseudonymous; no text of the node calls them
anonymised.

**The expiry is on the object.** 24 rolling months from the day of the
recording by default (`retention_months`, 1–60, a setting of the node); the
date is written on each object (`expires-at` in the audio's metadata, and
`expires_at` in its entry), and the purge — a minute after start-up, then
every six hours, or `POST /v1/admin/voice-archive/purge` — reads it there.
Changing the period applies to new recordings; an object without any date is
not deleted and is reported as `undated`. `EM_VOICE_ARCHIVE_PURGE=0` switches
the loop off.

**Consent withdrawn.** The next recording is not kept. The recordings already
kept leave every export at once; with `{"consent": false, "forget": true}` they
are deleted now as well, otherwise at their own expiry. An operator can say it
for a person who asks: `PUT /v1/admin/voice-archive/consents/{orcid}`.

**For operators.**

```
GET    /v1/admin/voice-archive                    switch, period, counts, store
GET    /v1/admin/voice-archive/entries            ?kind&phrase&outcome&speaker&since&until
GET    /v1/admin/voice-archive/phrases            per phrase: audio, outcomes, feedback
GET    /v1/admin/voice-archive/entries/{id}/audio listen
DELETE /v1/admin/voice-archive/entries/{id}
POST   /v1/admin/voice-archive/export             {"purpose": "arc", "phrase": "A21", …} → zip
GET    /v1/admin/voice-archive/exports            who exported, when, for what, which ids
```

`phrases` puts first the phrases that go wrong most often (corrected and
cancelled outcomes, plus the field's feedback that says it did not work), so
they can be listened to. The link to the phrasebook feedback is the phrase,
never the feedback's row, which carries an ORCID.

**The export** is a test set for the phrasebook task force and for ARC, made
only from recordings whose speaker has not withdrawn consent, then or since:
a zip with `manifest.csv`, `manifest.jsonl`, `README.txt` and
`audio/<id>.<ext>`. Who exported, when, for what and which entries stays
written.

**The text shown to whoever speaks** is on the node, in Italian and English:
`GET /v1/voice/disclaimer?lang=it`. It says what is kept, for how long, for
what, that the data are pseudonymous and not anonymous, and how consent is
withdrawn. It is a **draft** (`status: "draft"`, `approved: false`): the final
wording goes through the project's ethics work and CNR's data protection
officer.

**Trial users on the card** (E.D., 1 Jan 2027; until that day the «trial mode»
of `EM_NODE_TRIAL`, which now does nothing). `GET /v1/node` also carries
`trial`: `{"on": false, "count": 0}`, or `{"on": true, "count": n, "by":
"register", "it", "en"}` — the node COUNTS in its register the people marked
as trial users (and the test iDs, trial users by definition) and says so:
weak passwords on purpose, put no real data on it. The number, never the names.
On an institutional node it also carries `"password_door": true`: there those
people, and only them, sign in with a password of the node instead of ORCID. A
register that cannot be read turns it on with `count: null`. The same block is
in `GET /v1/auth-config` (`trial`) and in the `host_info` of every room
(`host_info.trial`), so that a sign-in page and the editor paint it red before
anybody works. A client shows it before the sign-in. The mark
(`POST|DELETE /v1/admin/people/{orcid}/trial`, with a reason and
`i_confirm_trial_user: true`) and the whole story are in
`docs/NODE-ADMIN-API.md` («Trial users»).

**Whose child it is, and who manages it** (1 Jan 2027, MICRO-angolo-1). `GET
/v1/node` carries `parent` and `managed_by`, two strings, empty when there is
nothing to say. `parent` is the name the institutional node gives itself (the
one it signs the twinning ticket with), read from the twinning this node
accepted; empty when there is no twinning or when its campaign has ended. With
two institutional nodes it is the most recently accepted one. Only the name:
no key, no fingerprint, no address. `managed_by` is one free line written by
the manager in the console («Who manages this node»: a person or an office, at
most 160 characters), empty until somebody writes it and never filled from the
register's operators. A sign-in page writes «field node · child of …» and, to
whoever is missing from the list, «ask … to add you». Set with `PUT
/v1/admin/node-card` (`docs/NODE-ADMIN-API.md`).

```bash
curl -s $NODE/v1/node | jq '{kind, name, parent, managed_by}'
```

```json
{"kind": "field", "name": "Campo Gallese", "parent": "CNR-ISPC", "managed_by": "Ufficio scavi CNR-ISPC"}
```

**Asking for access to an institutional node** (1 Jan 2027, MICRO-angolo-3).
`GET /v1/whoami` carries `enrolled`: true for whoever a person put in the
node's register (People, a package, the accredited list), an operator, an
editor by the deployment, and in dev mode; false for whoever ORCID let in and
the node does not know. Such a person reads «ORCID recognised you; this node
needs you to be enrolled» and may leave **one** request:

```bash
curl -s -H "Authorization: Bearer $TOKEN" $NODE/v1/access-request
curl -s -H "Authorization: Bearer $TOKEN" -X POST $NODE/v1/access-request \
  -H 'Content-Type: application/json' -d '{"text": "Irene, survey of trench 3 with Anna."}'
curl -s -H "Authorization: Bearer $TOKEN" -X DELETE $NODE/v1/access-request   # withdraw
```

```json
{"orcid": "0000-0001-5109-3700", "enrolled": false, "on": true, "institutional": true,
 "may_ask": false, "managed_by": "Ufficio scavi CNR-ISPC", "text_max": 500,
 "request": {"orcid": "0000-0001-5109-3700", "name": "Irene Rilievo",
   "text": "Irene, survey of trench 3 with Anna.", "asked_at": "2027-01-01T16:00:00Z",
   "state": "pending", "decided_at": null, "note": null,
   "delete_after": "2027-04-01T16:00:00Z", "state_words": {"it": "in attesa", "en": "waiting"}},
 "sentence": {"it": "La tua richiesta è in attesa: …", "en": "Your request is waiting: …"},
 "privacy": {"it": "…", "en": "Your request is read by the people who manage this node. …"}}
```

The rules. **Never anonymous**: a request is made with a token the node gave
after an ORCID sign-in (`auth_mode: orcid`), and the iD and the name are the
ones ORCID verified; a password sign-in is `403 not_orcid`, dev mode is `409
no_identity`. **One per person**: one waiting is `409 already_waiting`; a
withdrawn or accepted one lets you ask again; one the manager closed stays until
the node deletes it (`409 closed_recently`, with the date). **A ceiling**: with
50 requests waiting on the node, `429 full`. **Only institutional nodes, and
only when the manager switches them on** (off by default): otherwise `409 off`,
and the card says `access_requests: {"on": false}`; on, `{"on": true, "it",
"en"}`, never a number. The text is one or two lines, at most 500 characters
(`422 text`); enrolled people get `409 enrolled`. Every refusal carries
`reason`, `it` and `en` (and `detail`, in English). `state` is `pending` ·
`accepted` · `closed` · `withdrawn`; `note` is the manager's optional line on a
closed request. **Personal data**: the managers read it; the node deletes a
waiting request after 90 days and one with an outcome after 30
(`delete_after`); the node's event log keeps the iD, the date and the outcome
(`access_request.asked`, `.accepted`, `.closed`, `.withdrawn`, `.deleted`),
never the text. What the manager does is in `docs/NODE-ADMIN-API.md` («Access
requests»).

What this does not do, measured on 1 Jan 2027: the realm the node ships
(`em accredited first login`) lets in through ORCID only an iD that already has
an account in Keycloak. A stranger is stopped by Keycloak before the node sees
them, and gets no token to ask with. Today the request reaches the people who
have an account in the realm and are missing from the node's register.

**My account here: your own data and your own password** (1 Jan 2027,
MICRO-angolo-4, `app/my_account.py`). Until then only the manager changed a
password (`POST /v1/admin/people/{orcid}/password`), or the person the first
time (`/v1/enrol`, `must_choose`); name, language and picture were not the
person's data. Now whoever holds a token of the node reads and changes their
own:

```bash
curl -s -H "Authorization: Bearer $TOKEN" $NODE/v1/me/profile
curl -s -H "Authorization: Bearer $TOKEN" -X PATCH $NODE/v1/me/profile \
  -H 'Content-Type: application/json' -d '{"lang": "it"}'
curl -s -H "Authorization: Bearer $TOKEN" -X PUT $NODE/v1/me/picture \
  -H 'Content-Type: image/jpeg' --data-binary @me.jpg
curl -s -H "Authorization: Bearer $TOKEN" -X DELETE $NODE/v1/me/picture
curl -s -H "Authorization: Bearer $TOKEN" -X POST $NODE/v1/me/password \
  -H 'Content-Type: application/json' -d '{"current": "…", "new": "…"}'
```

```json
{"orcid": "0000-0001-0000-4001", "name": "Mario Rossi", "name_from": "hand",
 "name_editable": false,
 "name_words": {"from": "hand", "changed_by": "manager",
   "it": "Il tuo nome qui l'ha scritto chi gestisce il nodo: lo cambia lui, in Persone.",
   "en": "Your name here was written by whoever manages the node: they change it, in People."},
 "profile": "user", "enrolled": true, "in_register": true,
 "lang": "it", "lang_at": "2027-01-01T17:00:00+00:00",
 "languages": ["en", "it", "ro", "el", "es", "pl"],
 "picture": {"set": true, "at": "2027-01-01T17:01:00+00:00", "sha": "3f9a…",
   "url": "/v1/me/picture", "here": true, "max_bytes": 1048576, "side": 256,
   "formats": ["png", "jpeg", "webp"]},
 "password": {"here": true, "ready": true, "min_length": 4},
 "managed_by": "Ufficio scavi CNR-ISPC"}
```

- **The name follows where it came from** (`name_from`, 28 Dec 2026): ORCID's
  is read-only here and changes on orcid.org, read again at the next ORCID
  sign-in; the one a manager wrote (or one without a source: a package, the
  accredited list) is changed by the manager, in People. `PATCH` with a
  different `name` is `409 name_from_orcid` or `409 name_by_manager`, with the
  sentence; the same name passes, so a client may send the whole profile.
- **The language** is one of the console's (`languages`), or `null`; kept
  with its date (`lang_at`). Clients PROPOSE it, the person decides: the screen
  belongs to the computer.
- **The picture** is the file itself in the body of `PUT /v1/me/picture`: PNG,
  JPEG or WebP, read from its first bytes (not from `Content-Type`), at most
  1 MB (`413 picture_too_big`, checked before anything is decoded); more than
  40 million pixels is `400 picture_too_large`, anything else `400
  not_a_picture`. The node **re-encodes** it: turned upright by the camera's
  orientation, cropped to the centre square, 256 px, written as a JPEG with no
  metadata at all (no EXIF, no position, no camera, no date); transparency
  becomes white. `GET /v1/me/picture` and `GET /v1/people/{orcid}/picture`
  answer `image/jpeg` with an `ETag` (the fingerprint, `304` on
  `If-None-Match`) and `Cache-Control: private, no-cache`, to **whoever holds
  a token of this node** — the people present in a room recognise each other;
  never public, never on the card. `DELETE /v1/me/picture` or `PATCH
  {"picture": null}` takes it away in one gesture. Without Pillow the door is
  `501 no_pictures_here` and the capability says false.
- **The password**, only where the node gives passwords of its own (field and
  personal nodes) or to a trial user — elsewhere `409 orcid_only`: the ORCID
  password changes on orcid.org. It asks for the current one (tried on the
  node's direct grant, as the entrance by name does), uses the minimum the node
  declares for you (`too_short`, with `min_length`), and the **same wait** as
  the entrance by name: a wrong current password counts as a wrong password
  there, and a wait that started there holds here (`401 wrong_password`, with
  `tries_left` or `retry_after`; `429 too_many` with `Retry-After`). A person
  without a password here yet is `409 first_time` (the card's code, or the
  manager); the same password again is `400 same_as_before`; a node that cannot
  check now is `503 not_ready`, and the password stays as it was. Changed,
  **every session of the person closes** (other windows, other phones) and the
  answer carries a new one for whoever changed it (`access_token`,
  `refresh_token`, `expires_in`, and `refresh_at: POST
  /v1/field-sign-in/refresh`, on every node that gives passwords of its own —
  since 1 Jan 2027; before, on a field node only, and elsewhere the page stayed
  in only until that token expired). The log says `person.password_changed`,
  never the password.
- Every refusal carries `reason`, `it`, `en` and `detail`. Writing needs an iD
  the register knows and enrolled (`404 not_in_register`, `403
  not_enrolled`); dev mode is `409 no_identity`. The log keeps
  `person.lang_set`, `person.picture_set` (the size), `person.picture_removed`.
- `GET /v1/health` says `capabilities.my_account`, `my_account_picture`
  (Pillow is there) and `my_account_password` (the node gives passwords and can
  check them now). The node console shows all of it on «Your rooms», under the
  rooms: «My account here».

**The travelling person: language and picture between centre and field** (1 Jan
2027, MICRO-angolo-5, `app/travelling.py`). What you choose on one node follows
you to its twin: the language and the picture travel in the same signed
envelope as the people (`docs/NODE-ADMIN-API.md`, «A package of people» and
«Verified, not verified, reconciled»), at every synchronisation round. What
you see in your account:

- `GET /v1/me/profile` adds `lang_from` (the node where you chose the
  language), `picture.from` (where you put the picture) and `picture.arriving`
  (a newer picture chosen on another node whose bytes arrive with the next
  round: until then the previous one stays).
- **Whoever changed last wins** — you, on whichever node, with the date and the
  node beside it; dates are brought to the receiving node's clock. A manager
  who takes your picture away does it on their node only. The name keeps its
  own rules (`name_from`): it does not travel over the one written here — it
  travels as a **proposal** (below).
- **Taking your picture away travels** as far as putting one: the node keeps
  the date of the removal (`picture.set: false`), and the other node removes it
  too at the next round.
- Passwords, tokens and e-mail stay on each node, as before.

**The name from ORCID travels as a proposal** (1 Jan 2027, E.D. 18:11,
`app/travelling.py` §5). If you correct your name on orcid.org and log in with
ORCID at the institutional node, the field node does not rename you by itself —
there your surname is the key of the log-in by name. The new name arrives
beside the one in use, and the field's manager accepts it or leaves it. Until
then you log in with the words of the name of today. `GET /v1/me/profile`
carries `name_proposal`:

```json
"name_proposal": {"name": "Carla Bianchi", "current": "Carla Rossi", "source": "orcid",
                  "from": "central.example", "at": "2027-01-01T17:40:00+00:00",
                  "arrived_at": "2027-01-01T17:45:12+00:00", "waiting": true}
```

`null` when nothing waits. `at` is when ORCID wrote the name on `from`
(brought to this node's clock; null for a name written before 1 Jan 2027);
`arrived_at` when the proposal arrived here. Once accepted, `name` is the new
one, `name_from` is `orcid` and `name_proposal` is `null`; a proposal the
manager leaves is `null` too, and comes back only if the name from ORCID
changes again. Whoever is already in when the manager accepts stays in: the
session belongs to the iD, not to the name.

**The sign-in regime on the card** (29 Dec 2026). `GET /v1/node` carries
`sign_in`: `{"regime": "field" | "standard" | "orcid" | "trial", "min_length", "by_name",
"it", "en"}` (`trial`, with `"trial": true`, `trial_users` and
`trial_min_length`, since 1 Jan 2027: an institutional node with trial users —
ORCID for everybody, a password of the node for them only, and what they sign
came in through that door, not through ORCID; a standard node with trial users
carries `trial_users` and `trial_min_length` too: 4 characters for them, on
purpose). On a node that declares itself a field node (`EM_NODE_KIND=field`)
passwords need at least **4** characters (8 elsewhere) and people may sign in
with their **name** instead of their iD: the node declares it, because a
signature is worth the door it came in by. `GET /v1/auth-config` repeats the two
facts a sign-in page needs (`password_min_length`, `field_sign_in`), and the
twinning receipt carries the same block to the institutional node, which shows
it per field in `GET /v1/admin/twinning` (`field_sign_in`).

`sign_in.choose_password_url` (1 Jan 2027, E.D.'s decision on the StratiField
report «le quattro frasi», question 3): the address of the node's page where a
person on their first time chooses their password — the card page with the QR
(`/home/enrol.html`), absolute or relative to the node root (today relative).
Absent when the node gives no passwords (`regime: orcid`) or has no such page.
The twinning receipt's `sign_in` block does not carry it.

**Stay logged in on this computer** (1 Jan 2027, `app/stay_logged_in.py`). The
realm's sign-in page carries a box, empty by default: «Resta collegato su
questo computer — spuntala solo su un computer tuo» / «Stay logged in on this
computer — tick it only on a computer of your own». Ticked, the realm session
lasts **14 days**, also with the browser closed; empty, everything is as before
(30 minutes idle, 10 hours at most, Keycloak's factory values). Access tokens
keep their lifespans (900 s on `em-console`); with the box ticked the refresh
token lives as long as the session. Signing out ends it on that browser; a new
password set by the node and a person removed end **all** the person's
sessions (`POST /users/{id}/logout` on the realm, because Keycloak's
`reset-password` alone leaves them open — measured on 24.0.4). Keycloak does
not carry the box through an external provider, so a page that sends people
straight to ORCID shows the box **before** leaving and, ticked, adds
`em_remember=1` to the authorization request; a small compiled Java
authenticator (`em-remember`, one file in Keycloak's `providers/` folder, no
preview feature) in the flow the realm runs after every ORCID sign-in carries
it to the session. The
node declares what its realm does: `GET /v1/node` → `sign_in.remember_days`
(14; 0 when the realm has no box; `null` when the node cannot read its realm)
and `sign_in.remember_orcid` (the box travels through ORCID); `GET
/v1/auth-config` → `remember_days` and `remember_param` (`"em_remember"`, empty
when the box does not travel through ORCID: then the door shows it only on the
realm's password page). The twinning receipt does not carry them. The name
sign-in of a field node (`POST /v1/field-sign-in`) is unchanged. An existing
realm gets all this with `python -m app.stay_logged_in --apply` (see
`dev-stack/keycloak/README.md`).

```bash
curl -s $NODE/v1/node | jq '.sign_in | {remember_days, remember_orcid}'
curl -s $NODE/v1/auth-config | jq '{remember_days, remember_param}'
```

**Signing in by name on a field node.** `POST /v1/field-sign-in`, no token,
`{"who": "Rossi", "password": "…"}`: the node finds the people of its register
whose name holds every word written (no case, no accents, whole words) and
tries the password on each in Keycloak. Two people with the same surname are
told apart by their password; no iD is ever shown. Answers: 200 with
`access_token`, `refresh_token`, `expires_in`, `orcid`, `name`. Every other
answer carries, since 1 January 2027 (E.D.; before, one sentence for all),
`reason` for machines, the sentence in `it` and `en`, and `detail` (the English
one, where clients read it before):

| status | `reason` | when |
|---|---|---|
| 401 | `not_listed` | nobody of the register has that name (or iD); names the manager when the node card says it (`managed_by`) |
| 401 | `wrong_password` | on the list, and the password is a different one; says how many tries are left before a wait, and `retry_after` when this one started it |
| 401 | `first_time` | on the list, and no password here yet; `card_code: true` when an enrolment code waits for them (the card), otherwise the first password comes from the manager |
| 409 | `must_choose` | the password was a temporary one given by the manager (`must_choose: true`, `min_length`): send it again with `new_password` |
| 409 | `same_name` | one password is right for two namesakes, or too many people share the name: write first name and surname |
| 429 | `too_many` | this person is waiting: `retry_after` seconds, and the `Retry-After` header |

The wait is per person, from the fifth wrong password: 30 seconds, then 1, 2,
5 minutes, and there it stays; a right password or the manager
(`DELETE /v1/admin/field/waits/{orcid}`) clear it, and an open session is never
touched. Two namesakes are still told apart by their password, and no iD or
name beyond the words written is shown. The session is renewed through the node,
`POST /v1/field-sign-in/refresh` with `{"refresh_token"}`, because the client
is the node's own (confidential). The sign-in by name is for a declared field
node only; **the renewal is on every node that gives passwords of its own**
(E.D., 1 Jan 2027, 18:11), because the node opens a session with its client
also after a changed password (`POST /v1/me/password`): field, personal, an
undeclared node, and a trial user on an institutional node. The rule is the one
that decides who gets a password (`node_kind.gives_field_passwords`, plus the
trial users). On an institutional node the node reads whose session it is from
the token the realm just gave back to it, never from the caller: anybody but a
trial user is `409`, and with no trial user at all the node answers `409`
without asking the realm. A refresh token the realm refuses is `401` («the
session ended: log in again»). The rest — the card with the QR,
the code the field manager issues (`POST /v1/admin/field/enrolment-code`) and
the cards (`GET /v1/admin/twinning/fields/{field}/cards`) — is in
`docs/NODE-ADMIN-API.md`.

**The card.** `GET /v1/node` carries `voice`: `class` and `commands` from the
node's class, and `archive` — `on`, `retention_months` and `retention_days`
(an approximation: the truth is calendar months and the date on each object),
`until` when an operator declared the end of the collection phase,
`disclaimer` (`version`, `status: draft`, `approved: false`, `text` per
language, `url`), `consent`, `consent_default`, `deposit`. No `gpu`: whether
ARC's engine runs on a GPU is ARC's configuration, which the node does not
know; StratiField derives it from the class.

Settings: `EM_VOICE_ARCHIVE_DIR` (a folder; otherwise the node's bucket with
the prefix, or `EM_VOICE_ARCHIVE_BUCKET`, or beside the snapshots),
`EM_VOICE_ARCHIVE_MAX_BYTES` (200 MB).

## Feedback on the AI tools: thumbs up and down (1 Jan 2027)

Asked by E.D. on 29 December 2026. After a transcription, after the action the
node understood, after an answer of `/v1/ask`, an assistant's proposal, an
extraction or the reading of an image, the person says **up** or **down**, with
a comment **if they like**. One store for every mechanism, beside the rooms and
never in a graph; the phrasebook feedback is its `voice.understand`.

```
POST   /v1/ai-feedback        {"mechanism": "voice.understand", "verdict": "down",
                               "comment": "", "ref": {"archive": "va-…", "proposals": ["p_81f2"]}}
                              → 201 {id, speaker, replaced, checks, …}
PATCH  /v1/ai-feedback/{id}   {"verdict": "up"}
DELETE /v1/ai-feedback/{id}
GET    /v1/me/ai-feedback
DELETE /v1/me/ai-feedback     the deletion on request
```

The card (`GET /v1/node` → `ai_feedback`) says whether the node collects and for
which mechanisms: a client shows the thumbs only there, and a `409` says the
switch is off. Pseudonymous with the voice archive's rule (the same `speaker`),
never an ORCID; the room stays, in the exports too (E.D., 1 Jan 2027). The
same person on the same object changes their thumb rather than adding one. The
whole contract — mechanisms, `ref`, what the node checks, the picture per
version, the export with the consented recordings — is
[docs/AI-FEEDBACK.md](AI-FEEDBACK.md).

## A study in its room after s3Dgraphy dev253 (29 Dec 2026)

**The room converts the document when it opens it.** s3Dgraphy 1.6.0.dev253
moves 44 keys out of `node.data` — author, date, licence, tool, device, note —
into nodes, edges and declared fields (`s3Dgraphy/docs/data-to-nodes.md`). The
library converts when it opens a *file*, not when it reads a document already in
memory, which is what this node does. Left alone, a room could hold the two
forms at once: a page writing the new one and a page reading the old one see two
different authors, and nobody is told. So the first time a working copy of a
room is built (after a start, after a repair, when a document has just entered),
the node:

1. looks, without reading the graph, for keys the library would move; on a
   converted document with its verdict this scan is the whole cost of opening
   (about 1 ms for 2,500 nodes);
2. if there are some, reads each graph **once**, converts it with
   `s3dgraphy.data_to_nodes.migrate` and applies the difference as ordinary
   operations (`add_node`, `add_edge`, `update_field` with `remove`): they go
   into the room's log, so a client coming back with an older copy and a
   `since` receives the conversion in its replay, as it receives anybody's work;
3. in the same reading computes the verdict of `api.validate` — the
   contradictions in time of dev252 included — and never blocks anything: a
   contradictory document enters, opens and is worked on.

What it did is written in the document's header and told at the door:

```
header.room_form = {
  "conversions": [{"what": "data_to_nodes", "library": "s3dgraphy 1.6.0.dev253",
                   "at": "2026-12-29T20:00:00Z", "applied": 742, "refused": 0,
                   "graphs": {"<graph>": {"moved": 388, "noted": 0, "operations": 742,
                                          "keys": ["document.author", "document.date", …]}}}],
  "verdict": {"library": "s3dgraphy 1.6.0.dev253", "at": "…", "ok": false,
              "graphs": {"<graph>": {"ok": false, "issues": 1, "warnings": 0,
                                     "records_total": 1,
                                     "records": [{"code": "time.order_cycle", "level": "error",
                                                  "nodes": ["US.1", "US.2"],
                                                  "message": "…", "message_en": "…"}],
                                     "issues_text": ["…"]}}}}

host_info.room_form = {"converted": true,
                       "last_conversion": {"what": "data_to_nodes", "library": "…", "at": "…"},
                       "conversions": 1,
                       "verdict": {"ok": false, "issues": 1, "time_records": 1,
                                   "graphs_not_ok": ["<graph>"], "library": "…", "at": "…"}}
```

`host_info.room_form` is `null` when the room has nothing to say (an empty
room). A conversion is saved at once — the room rewrote somebody's document, and
that must not live only in memory —; a verdict alone is not (it would be a save
and a revision nobody made), and reaches the store with the room's next save. A
room nobody writes in computes it again once after each restart. The verdict is the one of the document **as it entered** (or as it was
converted), with the date and the library beside it; it is not computed again at
every opening, because on a small node it costs. `POST /v1/validate` gives the
verdict of now. Opening again converts nothing on a converted document; a page
that still writes `data.author` puts the old form back, and the next opening of
the working copy moves it again (two authors, both said).

**`POST /v1/validate`** answers `report.records` (dev252): the contradictions in
time with their code (`time.contemporary_and_ordered`, `time.order_cycle`,
`time.date_outside_first_epoch`), nodes, sentence in Italian and English and the
cures. `report.ok` is false on a study with a stratigraphic cycle, which until
dev251 passed. The response is 200 as always.

**`POST /v1/export-ttl`** writes three comment lines before the triples:

```
# Written by s3dgraphy 1.6.0.dev253 through StratiGraph Server 1.6.0.dev183 (POST /v1/export-ttl).
# Read it with s3dgraphy 1.6.0.dev252 or later: a reader up to 1.6.0.dev251 loses is_after,
# has_same_time and changed_from and swaps the coordinates, without saying so.
```

and the header `X-S3dgraphy-Version`. **Whoever reads this Turtle must be at
s3dgraphy 1.6.0.dev252 or later**: since dev252 the sequence is said between the
geneses of the units, `changed_from` is an E93 and the coordinates of a WKT
follow the EPSG register, and an older reader loses the first three and swaps
the second without a warning. Since dev253 a documentary unit (USD) has the type
`crmarchaeo:A8_Stratigraphic_Unit` beside `em:DocumentaryVirtualSU`, and no
longer `em:VirtualSU`: a query on `em:VirtualSU` does not find it. After the
comment lines the body is `api.project_ttl`, byte for byte.

## Layout groups in a room: the `layout` frame (29 Dec 2026)

Places on the canvas do not travel as operations: a position states nothing
about the study. They travel on the socket in their own frame, `layout`, the
room keeps them in the document (`graphs.<id>.layout`, the place an em.json keeps
them) and the last one to arrive wins. Whoever joins later finds them in the
snapshot; the REST read of the document carries them too. This section is the
whole frame, because a client writes against it.

**A layout group** (BLOCKS, SHAFTS) keeps some nodes together on the screen and
states nothing: it lives in `layout.groups`, never in the graph (s3Dgraphy,
`spec/em-json/SPEC-1.2-ED.md` §2.6). Since today the frame carries it. A room
says so at the door, `host_info.layout_groups: true`, and `GET /v1/health` in
`capabilities.room_layout_groups`; a client that does not see the word keeps
layout groups out of a room.

### The frame a client sends

```json
{"v": 1, "type": "layout", "source": "emstudio", "graph_id": "<graph>",
 "payload": {
   "space": "",
   "positions": {"<node or layout group id>": {"x": 10, "y": 20, "w": 300, "h": 200},
                 "<id>": null},
   "folded":    {"<group or layout group id>": true},
   "groups": [
     {"id": "lg-blocks", "name": "BLOCKS", "members": ["SF.1", "SF.2"]},
     {"id": "lg-broken", "name": "Broken blocks", "members": ["SF.3"],
      "parent": "lg-blocks", "description": "…"},
     {"id": "lg-old", "dissolve": true}
   ],
   "whole": false, "swimlanes": [], "canvas": {}
 }}
```

- `space`: `""` is the Matrix (`layout.positions`); the id of a group — a node
  group of the graph **or a layout group** — is the inside of that group
  (`layout.group_spaces[<id>]`). May be left out in a frame that only carries
  `groups`.
- `positions`: a box `{x, y, w, h}` (finite numbers) or `null` to take the place
  away. A key is the id of a node, an instance inside a group
  (`<node>##<group>`), **or the id of a layout group** (its box). Any other id is
  dropped and said. May be left out when `folded` or `groups` are there.
- `folded`: `{id: true | false}`, closed or open, for everybody. A layout group
  goes in `layout.folded_groups` like a node group.
- `whole: true` is «Recompute layout»: it replaces the space (and with the Matrix
  may carry `swimlanes` and `canvas`). **It does not touch `layout.groups`**:
  layout groups cannot be computed.
- `groups` (optional) — **group by group**. Each record says *this group is
  made like this*, whole: `{id, name, members, parent?, description?}`, the form
  of the specification. The room touches only the groups the frame names and
  leaves the others where they are. A record for an id the graph does not have
  as a group makes it; for one it has, replaces it: a `parent` or a
  `description` that is not in the record is not there any more, `members` is
  the whole list. **Dissolving is said**: `{"id": …, "dissolve": true}`. The
  nodes stay; what was inside goes to the group that held it, as in yEd.
  Dissolving a group that is already gone is no error and changes nothing.

A frame without `groups` leaves every layout group as it is — a client that does
not know them cannot delete them, `whole` included. Silence never means a group
is gone.

**The rules are s3Dgraphy's** (`s3dgraphy.layout_groups`, from 1.6.0.dev252):
a name; members that are live nodes of the graph; an id that is not a node's; a
`parent` that is another layout group and does not put a group inside itself; a
node in one layout group at most. A node the frame puts in a group while it is
in another **moves** — the last to arrive wins, as for a place — and the group
it left is said in the answer and to the others. Within a frame, dissolutions
come first, then the groups, then the parents: a frame can make a group inside
another that it makes too.

**A `groups` that does not hold refuses the whole frame**: nothing of it is
written, positions included, and nobody else receives anything.

```json
{"type": "layout_result", "payload": {"applied": false, "code": "layout_group_refused",
  "reason": "no node 'US.99' in this graph", "group": "lg-blocks", "graph_id": "<graph>"}}
```

`layout_group_refused` carries the library's own sentence; `layout_malformed`
is the shape of the frame (`groups` not a list, a record without an `id`,
`members` not a list of strings, an id named twice in one frame).

### What comes back

To the sender, when the frame carried `groups` — a layout group is rare, and the
sender must know how the room wrote it:

```json
{"type": "layout_result", "payload": {"applied": true, "space": "",
  "groups": [{"id": "lg-blocks", "name": "BLOCKS", "members": ["SF.2"]},
             {"id": "lg-shafts", "name": "SHAFTS", "members": ["SF.1"]},
             {"id": "lg-old", "dissolve": true}],
  "dropped": [], "graph_id": "<graph>"}}
```

To everybody else in the room, the `layout` frame as the room applied it, with
who did it:

```json
{"type": "layout", "source": "em-server", "graph_id": "<graph>",
 "payload": {"space": "", "positions": {…}, "folded": {…},
             "groups": [ …the same records… ],
             "connection_id": "…", "author": "<ORCID iD>"}}
```

`groups` there is **every group that changed**, whole, also one the frame did not
name (a node left it to enter a named one; a group inside a dissolved one went
up a floor), and `{id, dissolve: true}` for each one that is no more. A
receiver applies each record as it is: replace the group with that id, or take
it away. A frame that changed no group has no `groups`. A position-only frame
still gets no answer when all goes well, as before.

**Two people at once.** Two people grouping in the same minute do not delete
each other's work: each frame names only its own groups. Two people changing
*the same* group at the same moment: the last frame to arrive wins, and one
change is lost — never a whole group. Who may make, change and dissolve a
layout group is who may move nodes (the `layout` verb: editor and above; a
viewer gets `denied`).

The box of a dissolved group stays in `positions`, `folded_groups` and
`group_spaces` under its id, as the place of a removed node does: a reader
ignores an id that is neither a node nor a layout group.

## Every route

Grouped as `/docs` groups them; `token` says whether a bearer token is needed.
This table was copied from the README on 17 October 2026 and is not held to the
code; the README's is (`tests/test_la_documentazione_dice_il_vero.py`), and it
is the complete one. The node console's own routes are told in
`docs/NODE-ADMIN-API.md`, the vocabularies in `docs/VOCABULARIES-API.md`.

| endpoint | what it does | token |
|---|---|---|
| `GET /v1/auth-config` | How to sign in to this node: realm, client and endpoints *(meta)* | — |
| `GET /v1/node` | What this node offers: its services and where they live *(meta)* | — |
| `GET, PUT /v1/admin/node-card` | Who manages this node (one line on the public card) and whose child it is *(node)* | operator |
| `GET, PATCH /v1/me/profile` | Your account here: name (read-only, with where it came from), language, picture, whether you may change your password *(meta)* | yes |
| `GET, PUT, DELETE /v1/me/picture` | Your picture: PNG, JPEG or WebP, at most 1 MB, re-encoded by the node to a 256 px JPEG without metadata *(meta)* | yes |
| `GET /v1/people/{orcid}/picture` | A person's picture on this node, for whoever holds a token here *(meta)* | yes |
| `POST, GET /v1/admin/people/travel` | The travelling person: exchange languages and pictures with a trusted node now, and the last exchange per peer *(node)* | operator |
| `POST /v1/admin/people/{orcid}/name-proposal` | Accept or leave the name ORCID gives a person on another node: the name read back, `same_name` with a namesake *(node)* | operator |
| `POST /v1/sync/people/picture` | The picture of a travelling person, given or taken one per request, after everything else *(node)* | a signed envelope |
| `POST /v1/me/password` | Change your own password, where the node gives passwords: the current one, the minimum, the same wait as the entrance *(meta)* | yes |
| `GET, POST, DELETE /v1/access-request` | Your request for access to this institutional node: read it, make it (after an ORCID sign-in), withdraw it *(meta)* | yes |
| `GET, PUT /v1/admin/access-requests` · `POST /v1/admin/access-requests/{orcid}/accept` · `…/close` | The access requests: the switch, the list, accept with a profile, close with a line *(node)* | operator |
| `GET /v1/health` | Liveness, versions and what this node can do *(meta)* | — |
| `GET /v1/node/class` | Which class of machine this node runs on, and what to expect *(meta)* | — |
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
| `GET /v1/whoami` | Who this token says you are *(meta)* | yes |
| `GET /v1/people` | The names this node can put to an iD *(node)* | yes |
| `POST /v1/health/reach` | Knock now on every dependency, and refresh the health *(meta)* | yes |
| `GET /health` | Unversioned probe alias — same payload as /v1/health *(meta)* | — |
| `GET /open` | The web half of an «Open in…» link (an HTML page) *(rooms)* | — |
| `POST /v1/handoff/parse` | Read an «Open in…» link: which server, which room *(rooms)* | — |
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
| `DELETE /v1/admin/assets/{ref}` | Remove an asset from the node (operators) *(node)* | yes |
| `GET, HEAD /v1/admin/assets/{ref}` | Download any asset, through no room (operators) *(node)* | yes |
| `GET /v1/admin/assets/orphans` | Assets a room's deletion left with no room (operators) *(node)* | yes |
| `GET /v1/admin/health` | The node's services, and how they are doing (operators) *(node)* | yes |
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
| `POST /v1/admin/rooms/{room_id}/archive` | Archive any room of the node (operators) *(node)* | yes |

## Where to read more

The long description of each route, on `/docs`, is the reference for what it
does and why. The design of the two reading routes, with the decisions and what
was measured, is `docs/SPEC-REST-LETTURA-STANZA.md`; synchronisation between the
field and the node is `docs/SYNC-FIELD-TO-CLOUD.md`.

The same room, seen by the person in it rather than by the program — the roles
as a team meets them, signing in, sharing, inviting, archiving — is
[Working in a room](ROOM-GUIDE.md); who may do what, and why, is
[People, profiles and roles](ROLES-AND-USERS.md). When a request on this page
is refused, the rule behind the refusal is written there.
