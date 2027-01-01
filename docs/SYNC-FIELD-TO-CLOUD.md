# Field ↔ cloud synchronisation — what exists, what does not

**Audience:** WP4, PSNC and partners. Written for somebody who does not have this
codebase open.
**Origin:** WP4 meeting of 22 September 2026, action #9.
**Status:** a census, not a design. Every claim below was measured against the
code on 22 September 2026 by running it, not by reading it. Where a claim could
not be measured, it says so.

> **The one-sentence version.** The hard half — deciding *who wins* when the same
> study is edited in two places at once — is built, tested and running: it
> resolves **per field**, not per document, using clocks and a declared
> tie-break, and it reports the value that lost instead of discarding it. What
> is missing is not the algebra. It is the **delivery**: nothing on one node
> today knows that another node exists, or which of its changes that other node
> has not yet seen.
>
> **Update, December 2026.** The delivery now exists, for documents rather than
> operations: a register of where trusted peers live (`/v1/admin/peers`), the
> inventory and reconciliation of what each side holds, and the sending and
> receiving routes. §2.4 tells it; the census below keeps its September wording
> where it is still useful as the record of what was missing.

---

## 1 · What is already solved, and by what

The merge algebra lives in **s3Dgraphy**, the domain library shared by every
tool in the ecosystem (the desktop editor, the Blender add-on, the field
assistant and the server all call the same code). It is a plain Python module
with no network and no framework, which is why it can be proved on a table.

Measured: `s3dgraphy/crdt.py`, 997 lines; `tests/test_crdt.py`, 644 lines,
**32 tests, all passing** (`pytest tests/test_crdt.py -q` → `32 passed in
0.08s`). The whole server suite is also green: **822 passed, 2 skipped**.

### 1.1 The granularity of a difference: per **field**

The meeting minutes record this as an open question — *"at what granularity is
the diff computed, whole document or single node?"* The answer implemented here
is neither: it is **per field, with per-field clocks**.

Measured, two people editing the same unit at the same time:

| | they both stamped their fields | neither stamped fields |
|---|---|---|
| A edits `description`, B edits `note` | **both edits kept**, zero conflicts | A's whole node wins; B's `note` is lost |

This is the single most important thing on this page for anybody building a
client, so it is stated as a rule rather than as a result:

> **If you write a field, stamp it.** A writer that stamps the fields it touches
> gets true field-level merging. A writer that only stamps the node degrades,
> silently and correctly, to last-writer-wins over the whole node.

The fallback is deliberate and is the hinge the whole design turns on
(`crdt.py:192`): a node that records *no* field clocks comes from a tool that
does not keep them, so the node's own last-edit stamp answers for every field; a
node that records *some* field clocks comes from a tool that stamps what it
writes, so a field without one has **not** been touched since the node was
created, and it falls back to the *creation* stamp rather than to the last edit.
Without that second rule, one person's edit to one field would overwrite
everybody else's untouched fields.

Both of our writers stamp per field: the graph editor and the field assistant
each emit one `update_field` operation per box, carrying one timestamp for the
whole saving gesture.

### 1.2 The conflict rule: clock, then author — and the loser is named

Measured directly against `compare_clocks` (`crdt.py:126`), which returns a pair
— the ordering **and the reason**:

| situation | result | reason returned |
|---|---|---|
| later instant vs earlier | later wins | `newer` |
| same instant, two authors | smaller author id wins | `tie-author` |
| same instant, same author | equal — nothing moves | `tie-author` |
| one side has no stamp | the stamped side wins | `unstamped` |
| neither side has a stamp | equal — nothing moves | `unstamped` |

The `unstamped` reason is not cosmetic. An absent stamp is treated as
*unknown*, never as *older*, and the reason travels so that a reader is never
told "the date decided" when the date did not decide.

**Equality means equality, and that is what makes replay safe.** Re-applying the
same operation returns `0`, which is neither a win nor a loss, so nothing moves.
Delivering the same batch twice is harmless.

Every decided field produces a record like this one — measured output, not a
schema:

```json
{"node_id": "US1", "field": "data.description", "reason": "newer",
 "winner": {"by": "anna",  "at": "2026-01-03T09:00:00Z", "side": "mine"},
 "loser":  {"by": "bruno", "at": "2026-01-02T09:00:00Z", "side": "theirs"},
 "loser_value": "riporto"}
```

The losing value is carried, not dropped. In archaeology the discarded reading is
exactly what a reviewer wants to see.

### 1.3 Deletions, and resurrection as a reported event

Presence is an OR-Set with tombstones; a deletion and a concurrent edit converge
to the same answer whichever order they arrive in, and an edit **later** than a
deletion brings the node back — which is a legitimate act, so it is counted and
reported as `resurrected` rather than performed quietly.

### 1.4 Where the report actually goes — measured, and it is a split answer

The prompt for this census assumed the losing value was computed and thrown
away. Measured, that is **half true**, and the half that is true is the half
that matters for synchronisation:

* **Offline file merge → shown.** When a person integrates somebody else's file,
  the editor renders a conflict panel: *"{winner} overwrote {loser} on {node}"*,
  per field, with a **"Keep {who}'s version"** button that restores the losing
  value one node at a time. (`EMStudio/frontend/src/main.ts:3193`.)
* **Live room → dropped.** When the same decision is made by the relay, the
  writer is told `applied` and a one-word `reason`, and the per-field outcome
  list — including `loser_value` — never leaves the server process.

So the awareness surface exists, and it is wired to the path that field↔cloud
synchronisation will *not* use. That is a gap in §2, not a solved item.

Since 17 October 2026 the HTTP batch route carries it out of the process:
`POST /v1/rooms/{id}/ops` answers with `conflicts`, one entry per field where a
value that had a clock lost, with `winner`, `loser` and `loser_value`. The
WebSocket relay still answers `applied` and a `reason` only.

### 1.5 Coverage, counted

The 32 CRDT tests, classified by name (each counted once):

| what it asserts | tests |
|---|---|
| convergence and order-independence | 6 |
| deletion, field removal and resurrection | 6 |
| garbage collection | 6 |
| field-level resolution and the clock fallback | 5 |
| the contract that writing a field stamps it | 4 |
| idempotence and refusal of a stale operation | 3 |
| a canonical digest, so the Python and TypeScript implementations cannot drift apart | 2 |

---

## 2 · What is not solved

Five items. Each was checked; two of the five turned out to be partly false as
originally stated, and they are corrected here rather than repeated.

### 2.1 There is no transport between two nodes — but the ingress already exists

**Correct as stated, and narrower than it sounds.**

In September there was no peer concept anywhere in the server: no node
registry, no per-peer cursor, no outbound client that speaks our own protocol,
and the only outbound calls were health probes, identity (JWKS) and the image
server. Since December there is a register of peers and an outbound driver
(§2.4); the per-peer cursor is still absent, by choice.

What **does** exist, and should not be rebuilt:

| piece | where | note |
|---|---|---|
| batch operation ingress | `POST /v1/rooms/{id}/ops` | authenticated, idempotent, up to 1000 ops per call; a stale or already-applied op comes back inside `refused` on a **200**, because for a convergent system the refusal *is* the answer |
| live operation ingress | `WS /v1/rooms/{id}/ws` | the same verbs, WIRE 2 envelope |
| asset ingress | `POST /v1/rooms/{id}/objects` | content-addressed, and the record that describes the file travels with it (profile `em-bucket-dtc/1`); `PUT /v1/rooms/{id}/asset` still takes bytes alone and is deprecated |
| rights ingress | `POST /v1/corpus/merge` | additive, keyed by UUID, idempotent |
| the wire format | WIRE 2 | versioned; a mismatched speaker is refused with a sentence, not half-understood |
| a durable offline queue on the field side | the field assistant's bridge | append-only, `fsync`ed, **unbounded**, delivered in order and stopping at the first failure rather than reordering |

So the missing piece is **neither an endpoint nor a format**. It is three things:

1. **an egress driver** — something on node A that reads its own journal and
   posts to node B;
2. **a per-peer cursor** — "what has B already acknowledged from me", which
   nothing records today;
3. **an attribution route for a third-party push** (see 2.5, which is the reason
   1 and 2 are not simply a script).

### 2.2 The op-log ceiling — real, but it does not fail silently

**Partly false as originally stated.** The retention limit is real
(`oplog.py:147`, `KEEP_OPS = 10000`, overridable by environment as `EM_OPLOG_KEEP`). Pruning keeps
the last 10 000 lines and writes a log line saying how many it dropped; the
compaction marker is deliberately rescued from the pruned region so that a
safety check cannot disappear along with the history that justified it.

Crucially, **a client whose cursor has fallen off the back of the log is
refused, with an explanation**, and handed the whole document instead
(`ws.py:268`, reason `incomplete`): *"this room's log only reaches back to X and
your cursor is Y: a partial replay would leave you believing you are caught up."*
That is the correct behaviour and it is already there.

The arithmetic, computed from operation sizes measured on a real room
(173 bytes/op median; a full ICCD unit sheet = 29 operations):

| recording style | units/day | ops/day | ceiling reached on day | 21 days |
|---|---|---|---|---|
| trench entry (~8 fields) | 30 | 300 | 33 | 6 300 ops · 1.1 MB |
| full ICCD sheet | 10 | 290 | 34 | 6 090 ops · 1.1 MB |
| full ICCD sheet | 30 | 870 | **11.5** | 18 270 ops · 3.2 MB |
| full ICCD sheet | 50 | 1 450 | **6.9** | 30 450 ops · 5.3 MB |

**The conclusion is conditional on a design decision that has not been taken.**
If synchronisation ships *documents* (merge two em.json containers), the ceiling
is irrelevant: the container carries the state, not the history. If it ships
*operation logs*, then a three-week campaign at full-sheet rates overruns the
retention on the field node, and the log that arrives has a hole in it — and
unlike the replay path above, **nothing on the receiving side would detect
that**, because a batch posted to `/ops` carries no claim about what precedes it.

The disk cost of raising the limit is small at measured sizes (10× would be
~17 MB per room); the reason not to raise it blindly is that it is bounded by
operation *count* and not by *bytes*, so a room with very long text fields
scales differently.

### 2.3 Compaction and long offline periods are, today, incompatible

**Correct, and now measured rather than argued.**

Compaction (`crdt.py:918`) discards tombstones and field clocks older than a
given instant. Its precondition is the entire safety argument: that instant must
be one **every participant has passed**. The server computes it as the minimum
delivery watermark across *connected* members (`rooms.py:869`) — and an absent
node is not a connected member. The code says so itself: *"an absent client can
come back with an old op-log, which this cannot know about. That is the declared
limit of GC at this stage."*

Measured, using the library directly:

```
 add_edge(01 Jan) → added      remove_edge(02 Jan) → removed      live edges: 0
 A · no compaction, the old add_edge arrives again → idempotent   live edges: 0
 B · compacted at 20 Jan (1 edge dropped), same op → added        live edges: 1  ← resurrected
```

So: **an operation older than the compaction point resurrects what was deleted.**
The graph would state again that two stratigraphic units are in a relationship
after somebody had established that they are not. That is not lost work; it is a
false assertion inside an archaeological record.

There is a guard, and it is good — but it is **on the wrong door**. It protects
the WebSocket rejoin path (`ws.py:258`, reason `unsafe`: *"your cursor is older
than this room's compaction point"*). It does **not** protect `POST /ops`, which
applies each operation with no comparison against the compaction point. An
offline node delivering three weeks of work through the batch endpoint would
walk straight past it.

Two facts make this tractable rather than alarming:

* it is a **precondition of an existing function**, not a missing function: the
  caller states the instant it can justify;
* the refusal machinery, the vocabulary and the "use the snapshot instead"
  fallback all already exist and are tested end to end.

Until it is decided, this is a **constraint to write down**: a node that has been
away longer than the other node's compaction window must **resynchronise from
the document**, not replay its history.

### 2.4 Assets are not in the graph — and rights already have a route

**Partly false as originally stated.** What links an asset to the graph is its
**digest**: an operation cites `sha256:…`, the object store is indexed by the
same `sha256:…`, and there is no identifier to keep aligned between them,
because the name of the content *is* the content. The asset route
(`main.py:1893`) reads the embargo from the graph on every request and never
caches it.

Rights are not stranded either. Every asset's provenance and licence live in a
**DTC corpus**, and there is already an additive, per-UUID, idempotent endpoint
for folding one node's corpus into another's (`main.py:3136`).

So moving one asset with its rights from field to cloud is, today, three calls
that all exist: upload the bytes, merge the corpus section, deliver the
operations that cite the digest — in that order, because an operation that
points at bytes nobody has yet is a false statement visible to everybody in the
room, whereas bytes nobody cites yet are merely an orphan object.

**Since 19 December 2026 the first half of the driver exists** and is symmetric,
so it was built without waiting for an answer from Poznań. `GET
/v1/rooms/{id}/inventory` says what a room cites and which of it this node
holds; `POST /v1/admin/sync/held` answers a peer's «of these digests, which do
you have?». The algebra that turns the two answers into four families —
*to send*, *to ask*, *nowhere* (cited and held by neither, which is a room
talking about bytes that are gone) and *both* — is `app/reconcile.py`, and it
is a pure function, so it is tested without lighting two nodes.

**Since 24 December 2026 the second half exists too** (`app/delivery.py`).
Three receiving doors, signed with the same envelope as `/v1/sync/ask` and
beside it on the public router — `POST /v1/sync/bytes` (the body is the bytes,
accepted only if they ARE the digest the signed envelope names),
`POST /v1/sync/corpus` (the corpus section, merged like `/v1/corpus/merge`) and
`POST /v1/sync/room` (the room's graph, which the door **refuses** while it
cites bytes the receiver lacks and the sender has not declared absent: the
order is enforced, not hoped for). One sending route per room,
`POST /v1/rooms/{id}/sync?peer=…` (trigger policy 2, by hand), and the
automatic round (policy 1) switched by an operator with
`PUT /v1/admin/sync/auto`. No register of transfers: the driver asks, sends
the difference, and asks again.

**Since 1 January 2027 the people go first, on a lane of their own.** Until
then the access list of a room travelled only inside the room's envelope, the
last step of bytes → corpus → room: measured, a byte that did not pass stopped
the room and the people with it, and the room's door refuses (409) while
somebody is connected. On a campaign with eight gigabytes of photogrammetry a
role taken away in the morning reached the institutional node hours later.
Now `POST /v1/sync/access` carries the people of one or more rooms — owner,
members with their role, those taken out — and nothing else; the driver sends
it **before the bytes** in every mode, the pull takes it as its first step
(`step: access`), and the automatic round sends it even outside the window,
when nothing else leaves. E.D.'s words: a change of access is tiny and is
about safety, the bytes are huge and are about comfort. The lane is **not
refused with somebody in the room** (every write re-reads the role; the
session of «Open with EMStudio» renews only with one), **creates no room**
(a list of people without its room is a name, not an access), and merges with
**the same rule** as the room's door. That rule since the same day also lets
**roles follow**: a member whose role arrived from the sender and was not
touched here takes the role the sender declares, up or down; a role given here,
or of before 1 Jan 2027, stays and is reported with both roles. A lane that
fails does not stop the round — the room still carries the people, and the
merge is idempotent. Details in `docs/REST-API.md`.

**Since 28 December 2026 a big file travels in pieces and resumes inside
itself.** A 6.58 GB `.3tz` in one POST was the whole file in the sender's
memory and a cut line that started from zero. Now the sender asks
`POST /v1/sync/bytes/offset` «how far have you got with this digest?» and
sends the rest with `PATCH /v1/sync/bytes`, 64 MiB a request, read from the
asset home 4 MiB at a time — the shape of the room's resumable uploads. The
half file is the receiver's state (`sync-<hex>.part` beside the upload
sessions), kept 7 days after its last byte and cleaned by the receiver at its
doors; the digest is checked on the whole file at the end. The timeout is the
silence of the line, not the duration. Still no register of transfers: the
offset is the length of a file, asked again every round. Details in
`docs/REST-API.md`.

**The pull does the same since the evening of 28 December 2026.** The field
that takes a big file from the institutional node keeps it in the same kind
of half file on its own disk, asks the rest a piece at a time
(`POST /v1/sync/pull`, `step: piece`) and resumes from its half file after a
cut line or a computer switched off; the institutional node gives each piece
from the asset home 4 MiB at a time. Details in `docs/REST-API.md`, «The pull».

**Since 25 December 2026 the stamps travel too** (MICRO-DTC5). The stamp is
no longer a bucket object (MICRO-DTC1 put it in an index), so the bytes lane
no longer carries it: the corpus lane does, in a `stamps` section of its own
beside the register — bytes in base64, never merged, filed on arrival through
`stamp_index.dissolve` with the original deposits and `via: sync:<node>`, the
road each deposit first came by (`origin_via`, since MICRO-DTC7) kept at every
passage — and
**before the bytes**, since a stamp is the record of a file and may wait for
it. The question (`/v1/sync/ask`) asks which stamps the peer holds, so only
the missing ones (or the ones with a deposit the peer lacks) are sent. An
older peer, which does not know the section, still receives files, register
and room, and the report says how many stamps stayed home; from an older peer,
the stamps it still sends as objects are taken from the bucket like the
migration does.

**Since 27 December 2026, policies 3 and 4** (E.D., 25 December). *Graph
only* (`mode=graph`): stamps, corpus and room travel without the bytes, and
the files the receiver lacks arrive as **references in transit** — a third
word beside held and `absent`, naming the sending node (from the signature)
and the home of the bytes there (`asset_homes`). The room door accepts them
without the 409, counts them, and the marks close by themselves when the bytes
arrive: the next full round asks for the difference, as always, and there is
still no register. *The window*: `window: {from, to, tz, outside}` in the
automatic policy, at the **field's** hour (the time zone is declared; without
it the window stays off and the door says so), crossing midnight as the
ordinary case, and outside it `nothing` or `graph` — «graph only by day,
everything at night». Policy 5 (*first the light*, derivatives made by the
node) is **not** built: E.D. decided no, for now.

**Since 28 December 2026, the clock of the field is a frame of reference.**
E.D.: «if the server knows what time it is in, and sends and records that
time, then it can be reconciled the way a map projection is reconciled». The
operation log already keeps the writer's `ts` beside the receiver's `at`
(`app/oplog.py`) and that is untouched; what was missing was the declaration
of the frame. Every signed question between the two nodes now measures how far
the asking node's clock is from the peer's (`app/clock.py`), writes it with
the moment it was measured, and every round's report, the node's card and the
console say it — or say it is not known. The window (policy 3) is believed only
in front of a measured clock within ten minutes; otherwise it is set aside and
the round sends everything, and says so. The node never corrects its own
system clock. Which timing policy to adopt stays open: E.D. has no preference.

For this pair D1 is decided **documents**: shipping operations needs a cursor
per peer, which is the register this design refuses. The graph is merged node
by node with `s3dgraphy.crdt.merge_payloads` on the section dictionaries, so
the editorial stamps of whoever did the work travel and win or lose on their
own clocks; the delivering node's name is written nowhere.

The property that had not been measured **was measured** on 24 December 2026
(`tests/test_il_merge_non_riattribuisce.py`): the corpus merge **preserves the
original attributor** — `attributed_by` and `created_by` arrive as the field
node wrote them, and the caller of the merge appears nowhere in the section.

This matches what was said in the meeting — that if rights and metadata must
travel too, the transfer goes **through the services, not storage to storage**.
The services are the only place that can read the graph and decide.

### 2.5 Identity is a precondition, and there is a specific trap in it

**Correct, and there is a concrete mechanism behind it.**

Measured: the author of an operation is always the **identity on the caller's
token**, resolved in ONE order decided by this service (`app/identity.py`,
2026-09-28): `orcid` → `ORCID` → `orcid_id` → `https://orcid.org/id` →
`preferred_username` → `sub`, the first claim that speaks deciding. StratiField
carries the same tuple and a test compares the two, so the node that writes the
note and the room that stamps it cannot disagree on who wrote it (before, with the
ORCID only in `orcid_id`, they did). The client's own
`author` field is **dropped before anything else**, on both the WebSocket and
the HTTP path (`ws.py:802` and `ws.py:1245`). The comment is explicit: *"an author nobody verified
is not an author."*

This is the right rule, and it has two consequences for synchronisation:

**Good news.** The identity is an **ORCID**, mapped in the identity provider from
a user attribute rather than derived from the account. Two realms — one on the
field node, one on the cloud — that both carry the same ORCID attribute for the
same person produce the **same** author string, with no account merging needed
for the merge algebra to work. Account merging remains desirable for
administration; it is not a precondition for correct conflict resolution.

**The trap.** The fallback chain degrades **silently**. A user whose ORCID
attribute was not filled in gets `preferred_username`, or failing that `sub` —
and `sub` is the account's internal UUID **in that realm**, which is different on
the two nodes for the same human. The merge would then treat one person as two,
and the tie-break "smaller author id wins" would be deciding between two names
for the same hand. Nothing today warns that this has happened.

**The blocking one.** Because the author is taken from the *caller's* token, a
node that forwards a batch of operations written by twenty different people
would have all twenty **re-attributed to whoever pushed them**. A synchronisation
service cannot use a service account. Either the pushing node holds a token per
person (not workable for a batch), or the receiving node must be able to accept a
*verified* author from a peer it trusts — which is a trust decision, not an
implementation detail, and it is listed in §3.

**The name is not the identity, but on a field node it is a key** (1 Jan
2027). The author stays the ORCID iD; the *name* beside it is per node (the
register of people), and on a field node it is also what a person types at the
log-in by name. So the name does not synchronise like the rest: the name
ORCID gives on the institutional node travels down in the people lines
(`orcid_name`, `app/travelling.py` §5) as a **proposal** that the field's
manager accepts or leaves, with the words that will open the door shown before
(`docs/NODE-ADMIN-API.md`). A proposal left stays silent (the node remembers it
on the person, `name_left`) until the name changes again. Nothing of what
anybody signed changes with a name: signatures are by iD.

---

## 3 · Decisions that remain open

Listed with what each one costs. None is chosen here.

### D1 · What travels: documents, or operations?

* **Documents** (merge two em.json containers, keyed by UUID). Uses code that
  exists and is tested; immune to the op-log ceiling (2.2); loses the fine
  ordering of who did what when; the whole container moves each time.
* **Operations** (ship the log). Cheap on the wire; preserves the record of the
  work; exposed to the ceiling in 2.2 and to the compaction hazard in 2.3, and
  both would need a new guard.
* **Both** (operations while the window allows, document when it does not).
  This is what the rejoin path already does for a *client*, so the vocabulary
  and the fallback exist. It costs one new thing: a **cursor per peer**.

### D2 · Compaction policy between nodes

Compaction and long offline periods are incompatible as things stand (2.3).
Options: never compact a room that has a known absent peer (cheap, but
bookkeeping grows without bound); keep a declared maximum offline window and
force a document resynchronisation past it (bounded, and costs an explicit
promise to the field team); or extend the existing `unsafe` refusal from the
rejoin path to the batch endpoint, so that a too-old delivery is *refused with
an explanation* rather than silently resurrecting deleted relationships. The
third option is strictly a safety improvement and is compatible with the other
two.

### D3 · Attribution across a trust boundary

See 2.5. Options: a per-person token held by the pusher (correct, impractical);
a signed, verified author carried inside the operation and accepted only from
peers on an explicit trust list (needs a new mechanism and an explicit trust
decision); or accepting that a synchronised batch is attributed to the node
rather than to the person (cheap, and it destroys the provenance that this
system exists to keep — noted because it is the default if nobody decides).

### D4 · Direction and topology

Field → cloud one-way, or bidirectional? The algebra is symmetric and costs
nothing extra either way, but bidirectional editing of the same room from two
nodes multiplies the exposure to D2. Also unresolved: whether the cloud node
runs as several replicas. Today one instance owns a room — this is a declared
and deliberate limit, not an oversight, and it is documented next to the code.

### D5 · Surfacing the losing value on the synchronised path

The per-field outcome, including the value that lost, exists at the moment of
the decision but is discarded before the answer leaves the server (1.4). A
synchronisation that resolves three weeks of concurrent work and reports only a
count would be worse in practice than the offline file merge is today. Carrying
it costs a field in a response and a place to show it; the display already
exists on the other path.

---

## 4 · What is needed from PSNC

1. **The answer to the minutes' Postgres-or-Virtuoso question — from your side,
   because ours is already determined by the facts.** In this system the
   **em.json container is the truth**, and every other form is a projection:
   RDF/Turtle, GraphML, IIIF manifests, the catalogue record. Postgres, when
   configured, is simply one of four interchangeable houses for that document
   (one row per revision, the original bytes served back unchanged), and the
   others are a directory, an object store, or memory. **There is no triple
   store in this system at all** — no Virtuoso, no Oxigraph, no Fuseki; Turtle
   is generated on demand from the container. So neither Postgres nor Virtuoso
   is the *object* of synchronisation. The object is the document, plus
   optionally its operation log. What we need to know is what **Virtuoso, on
   your side, must receive** — regenerated Turtle after each synchronisation, a
   stream of changes, or something else — and how stale it is allowed to be.

2. **A decision on D3, the trust boundary.** Whether the two identity providers
   can be arranged so the same person carries the same ORCID on both, and — if
   a node is to push work authored by other people — what mechanism you would
   accept for a verified third-party author. This is the item that blocks
   building anything, because it decides whether synchronisation is a script or
   a protocol change.

3. **The offline window you need to support, as a number.** The difference
   between three days and three weeks changes D1 and D2 (see the table in 2.2),
   and it is a field-practice question rather than an engineering one.

4. **Whether the cloud node is a single instance or replicated.** See D4.

5. **Test data of the real shape, if you have it** — a campaign's worth of
   units from a real excavation rather than our synthetic rooms. The ceiling
   arithmetic in 2.2 rests on one measured operation size and one measured sheet;
   the shape of the distribution would make it an observation instead of an
   estimate.

---

### Appendix · How to reproduce the measurements

```bash
# the merge algebra and its tests
cd s3Dgraphy && python -m pytest tests/test_crdt.py -q      # 32 passed

# the server, including replay refusal and resynchronisation end to end
cd stratigraph-server && python -m pytest -q                # 822 passed, 2 skipped

# the two most relevant suites by name
python -m pytest tests/test_resync_e2e.py tests/test_il_registro_che_dura.py -q
```

The named entry points, for a reader following the argument in the code:
`s3dgraphy/crdt.py` — `compare_clocks`, `field_clock`, `merge_payloads`,
`compact_section`; `stratigraph-server/app/ws.py` — `_replay_plan`;
`stratigraph-server/app/oplog.py` — `Journal`; `stratigraph-server/app/rooms.py`
— `gc_watermark`.
