# The field tools on the node's MCP surface

This page is for the teams that connect a voice or language client to a
StratiGraph node: the Athena Research Center (ARC) and its transcription
engine, ATRIUM, and anybody who builds an assistant for the people of an
excavation. It describes how such a client comes in, what it reads, which tools
it can call, and what happens between something said in a trench and a line
written in the study.

The general rules of the surface (one route, the person's token, proposals
beside the room) are in [the REST door](REST-API.md#an-assistant-in-the-room-the-nodes-mcp-surface).
This page adds the **field tools**, decided by E.D. on 13 December 2026: the
families of commands that archaeologists use on site, turned into typed tools.

## Two planes

The surface has one **mechanism** and many **tools**.

The mechanism is the same whatever the command: who comes in, how a proposal is
made, previewed and confirmed, who is the author, where the operation came
from, and how delicate it is. It lives in the server and does not change with
the commands.

The tools come from the **phrasebook**, which lives in the repository of the
recording templates (`stratigraph-templates/phrasebook/`). The phrasebook sorts
what people say in the field into twelve families (F01 to F12) and declares,
for each family, the tools that answer it. The node reads the compiled
phrasebook and offers its tools to every client in the same way, StratiField,
ATRIUM, EMStudio or a client of your own.

The generic operations (`add_node`, `update_field`, `remove_node`, `add_edge`,
`remove_edge`) stay available for EMStudio and for whatever the phrasebook does
not cover. They too are always proposals.

## Coming in

A client connects with the **token of a person**, that is with their ORCID iD.
There is no service key: what an assistant proposes is proposed in the name of
somebody, and what is written is signed by whoever confirms it.

On an institutional node the client obtains the token through the same sign-in
the browser uses (Keycloak, with ORCID). On a field node the node issues the
same identity offline. The token goes in the `Authorization` header of every
request:

```
POST /v1/mcp
Authorization: Bearer <the person's token>
Content-Type: application/json

{"jsonrpc": "2.0", "id": 1, "method": "initialize"}
```

The surface speaks JSON-RPC 2.0 over one `POST`, protocol revision
`2025-06-18`. The client sees only the rooms in which that person has a role,
with the rights of that role.

## What a client reads

The **resources** are read with `resources/read`:

| URI | What it holds |
| --- | --- |
| `em://node` | the kind of node, the roles its models cover, and its phrasebook |
| `em://phrasebook` | the families, the tools with their fields, closed values, risk and readback, the vocabularies with their terms, and which families are not available and why |
| `em://phrasebook/phrases` | the phrases, each with the tool it calls: the common ones and those this node keeps of its own |
| `em://rooms/{room}/document` | the room's study, as em.json |
| `em://rooms/{room}/changes` | what changed in the room in the last day |

The same declaration of the phrasebook is public on `GET /v1/node`, under
`phrasebook`: the version (`0.1.0`), the number of common phrases (276), the
number of phrases this node keeps of its own, how many reports from the field
it has kept on them (`feedback`, see *Feedback on the phrasebook* below), and
each family with its status:

```json
{"version": "0.1.0", "digest": "…", "phrases": 276, "local_phrases": 0, "feedback": 0,
 "languages": ["el-CY", "en", "es", "he", "it", "pl", "ro"],
 "families": [
   {"id": "F01", "name": "Opening and managing records", "status": "available",
    "reason": "", "tools": ["create_unit", "open_unit", "next_unit_number", "delete_unit"]},
   {"id": "F05", "name": "Finds", "status": "available",
    "reason": "", "tools": ["record_find"]},
   {"id": "F12", "name": "Geophysics and remote sensing", "status": "not_a_tool",
    "reason": "Geophysics and remote sensing are diary entries …", "tools": []}],
 "error": ""}
```

## The field tools

`tools/list` returns the field tools beside the generic ones. Every tool
declares its fields with their types, and its closed values: the kinds of unit,
the stratigraphic relations, the quantities, and the terms of the vocabularies
(colour, consistency, state of conservation, reliability, the material of a
find, the class and part of what is counted in a bag, the analysis planned for
a sample) taken from stratigraph-templates. A term is accepted by its label in any language of the
vocabulary, by a synonym, or by the concept's IRI.

Every tool takes `room`, and optionally `lang` (the language of the readback
and of the text written) and `graph_id`. A tool that proposes also takes
`model`, `note` and `source`.

The examples below are phrases of the phrasebook v0.1, with the call a client
makes from each.

### F01 · Opening and managing records

`create_unit` proposes a new unit. *«Create a new stratigraphic unit, number
2041, in Area B, Trench 4.»* (A01):

```json
{"name": "create_unit",
 "arguments": {"room": "basilica-iulia", "kind": "US", "number": 2041, "area": "B"}}
```

The node checks first that US 2041 is free in area B: neither a unit of the
room nor a number kept aside by somebody else. A number is a unit's name only in
its area, so US 2041 in area C is another unit. The answer carries the
sentence to read back:

```json
{"proposed": "5f0c…", "tool": "create_unit", "risk": "normal", "applied": false,
 "readback": {"en": "Create US 2041 in area B.", "it": "Crea US 2041 nell'area B."},
 "said": "nothing changed in the study: read the sentence back to the person; it is written only when they confirm"}
```

`next_unit_number` keeps the next free number aside, the same reservation as
`POST /v1/rooms/{room}/numbers`. `open_unit` returns the record of a unit with
its relations and attachments, and a sentence that reads it back (*«Read back
the description and stratigraphic relationships recorded for unit 2041»*, A06).
`delete_unit` proposes to delete a unit with its properties and relations; it
is delicate.

A unit is named by its number (`"2041"`), its label and number (`"US 2041"`) or
its node id. When two areas have a unit with the same number, the node asks for
the area instead of guessing.

### F02 · Describing deposits and structures

`describe_unit` writes the description and the closed values of the sheet.
*«Unit 2101 is dark grey silty sand, loose and moist, with rare angular
limestone fragments.»* (A07):

```json
{"name": "describe_unit",
 "arguments": {"room": "basilica-iulia", "unit": "2101", "color": "dark grey",
               "texture": "loose",
               "description": "silty sand, moist, with rare angular limestone fragments"}}
```

A term outside its vocabulary is refused with the terms there are. A value that
would replace one already written makes the proposal **delicate**.

### F03 · Stratigraphic relationships

`add_relation` proposes a relation between two units that exist in the room.
*«Unit 2304 fills cut 2303 and is overlain by unit 2305.»* (A21) is two calls:

```json
{"name": "add_relation",
 "arguments": {"room": "basilica-iulia", "unit": "2304", "relation": "fills", "other": "2303"}}
{"name": "add_relation",
 "arguments": {"room": "basilica-iulia", "unit": "2304", "relation": "is_overlain_by", "other": "2305"}}
```

The relation is written as the sheet writes it: *is overlain by* is the edge
`overlies` from 2305 to 2304, and the readback says it in the person's words
(*«US 2304 coperto da US 2305»*). A relation already recorded is not proposed
again, in either direction.

`remove_relation` proposes to remove a relation, and is delicate. *«Remove the
recorded relationship that unit 2903 covers unit 2904; it was entered by
mistake.»* (A57):

```json
{"name": "remove_relation",
 "arguments": {"room": "basilica-iulia", "unit": "2903", "relation": "overlies", "other": "2904"}}
```

### F04 · Measurements, coordinates and codes

`record_measurement` writes one measurement or elevation with its unit of
measure. *«For unit 2402, the top elevation at point P12 is 42.35 metres above
sea level.»* (A26):

```json
{"name": "record_measurement",
 "arguments": {"room": "basilica-iulia", "unit": "2402", "quantity": "elevation",
               "value": 42.35, "units": "m a.s.l.", "point": "P12"}}
```

### F07 · Attaching a file

`attach_file` attaches to a unit a file **already deposited** in the room's
bucket, named by its digest. *«Attach photo IMG 0048 to unit 2701 and label it:
northern section, viewed from the south.»* (A43) is a deposit through
`POST /v1/rooms/{room}/objects`, then:

```json
{"name": "attach_file",
 "arguments": {"room": "basilica-iulia", "unit": "2701",
               "object": "sha256:37f1ed70391043aeb39434da2601a7f09db279a8705f377f9d1bafa8f944ff73",
               "label": "northern section, viewed from the south"}}
```

The node checks that it holds the bytes and that they were deposited through
this room.

### F08 · Interpretation and dating

`interpret_unit` and `date_unit` write the interpretation and the dating in the
words of whoever gives them, uncertainty included. *«Unit 2803 is provisionally
dated to the late 2nd or early 3rd century AD, based on the pottery.»* (A51):

```json
{"name": "date_unit",
 "arguments": {"room": "basilica-iulia", "unit": "2803",
               "dating": "provisionally late 2nd or early 3rd century AD, based on the pottery"}}
```

### F10 · Corrections, confirmations and checks

`correct_value` proposes to change a value already written, and is delicate.
*«Correct the upper elevation of unit 2901 …»* (A55) and *«For unit 2902, I said
clayey silt, sorry, silty clay»* (A56):

```json
{"name": "correct_value",
 "arguments": {"room": "basilica-iulia", "unit": "2902", "field": "description",
               "value": "silty clay, dark brown"}}
```

The readback carries the value before and after: *«US 2902: change description
from «clayey silt, dark brown» to «silty clay, dark brown».»*

`cancel_last_proposal` is the *undo* said before anything is written: it throws
away your most recent proposal still waiting in the room. What is already
confirmed is undone with `remove_relation`, `delete_unit` or `correct_value`.
`missing_fields` says which boxes of a unit are still empty (*«Which mandatory
fields are still empty in unit 2906?»*, A60).

### F11 · Questions to the record

`query_units` lists the units of a room by kind, area or a word in their name
or description (*«Show me all the units recorded in Area B, Trench 4»*, A04).
`operations_from_recording` returns the operations written, and the proposals
waiting, that came from one recording. These tools only read: they make no
proposal.

### Families that are not tools

Finds (F05, `record_find`) and samples (F06, `record_sample`) are tools like
the others since the phrasebook of 15 December 2026: they are told in *Finds,
samples and bags*, below. The field diary (F09) and geophysics (F12) are
dictated text and requests for analysis, and are not tools.

## From proposal to confirmation

A field tool **proposes and never writes**. The proposal waits beside the room,
with its readback in each language, its risk class, the tool that made it and
its `source`. The client reads the sentence back to the person; on the phone,
reading it back is the confirmation step.

The person confirms with `confirm_proposal` on the surface, or with
`POST /v1/rooms/{room}/proposals/{id}` and `{"action": "confirm", "gesture":
"touch"}`. **The author of what is written is whoever confirms**, taken from
their token. The operations then go the way every write of the node goes, and
each carries `via: mcp`, the model declared, the tool, its `provenance`, and
the gesture that confirmed it (`confirmed_with`).

A proposal nobody confirms expires after seven days.

## The risk class

Each tool declares its risk class:

- **read** tools answer and propose nothing;
- **normal** tools make a proposal that any gesture confirms, the voice
  included;
- **delicate** tools change or remove what is already written: changing a
  value, removing a relation, deleting a unit. A delicate proposal is confirmed
  only with an explicit gesture, `touch`, `click` or `keyboard`. A
  confirmation by `voice`, or without a gesture, is refused, and the proposal
  stays waiting.

A normal tool that would replace a value already written becomes delicate for
that proposal, and its answer says what it would overwrite (`overwrites`,
`before`).

Delicate operations are **never written directly**, not even in a room whose
manager has turned direct writing on (`PUT /v1/rooms/{room}/mcp`). The generic
`apply_operations` refuses them and names `propose_operations` instead, which
marks the proposal delicate.

## The `source` argument, the `provenance` written

An operation that comes from a recording carries its provenance, beside `via`
and `model`. It is written in the room's register with the operation, and it is
how the operations to review are found when a transcript is corrected.

**Two words for the two sides, and the difference matters.** The client sends
it as the `source` argument of a tool, as in the example below. The node writes
it into the operation under **`provenance`** — because `source` is already a
word an operation owns: on an `add_edge` it is where the edge starts. Stamping
the provenance there overwrote the origin of every edge a spoken command made,
which is how a unit created with its area stopped belonging to it (measured on
StratiField's bench, 15 December 2026). Operations written before that day
carry the stamp in `source`; they are read as provenance and never rewritten,
and an edge among them has no origin to give back.

| Key | What it holds |
| --- | --- |
| `object` | the digest of the recording in the room's bucket, `sha256:<hex>` |
| `start`, `end` | where in the recording, in seconds |
| `transcript_version` | the version of the transcript the sentence was read from |
| `engine` | the engine that made the transcript: an id of the node's list of models |
| `path` | who interpreted the sentence: `rules` (the phrasebook) or `llm` (a model) |
| `phrase` | the id of the phrase of the phrasebook, when there is one (`A21`, or `A21:it`) |

```json
{"name": "interpret_unit",
 "arguments": {"room": "basilica-iulia", "unit": "2805",
               "interpretation": "a probable roof collapse; not enough evidence that it resulted from a fire",
               "model": "ministral-3:8b",
               "source": {"object": "sha256:ab…", "start": 12.5, "end": 15.0,
                          "transcript_version": "v1", "engine": "arc-asr",
                          "path": "llm", "phrase": "A53"}}}
```

An edge carries its provenance like a node: a relation said out loud is told by
somebody too.

```json
{"op": "add_edge", "id": "US105__is_in_location__B", "edge_type": "is_in_location",
 "source": "US105", "target": "B", "via": "mcp", "tool": "create_unit",
 "provenance": {"object": "sha256:ab…", "start": 2.0, "end": 4.5,
                "path": "rules", "phrase": "A11:it"}}
```

The node checks the shape: a digest, seconds that are not negative and an end
after the start, a path that is `rules` or `llm`. An engine the node does not
list, or a phrase it does not know, is kept and marked (`engine_listed: false`,
`phrase_known: false`), because the provenance of a real recording is worth
more than a tidy refusal.

## Reading a recording and depositing a corrected transcript

A recording and its transcripts are objects of the room's bucket, and go
through the bucket's own door.

1. **Read the recording**: `GET /v1/rooms/{room}/asset/{ref}` returns the bytes
   (Range requests welcome), and `GET /v1/rooms/{room}/objects/{sha}/dtc`
   returns its story.
2. **Deposit a corrected transcript as a new version**: `POST
   /v1/rooms/{room}/objects` with the new file and its record
   (`em-bucket-dtc/1`). The earlier transcript stays as it was: a transcript
   is never overwritten. When a model of the node produced the correction,
   the record carries the receipt of that call (`transformation.model_call`),
   and the node writes the derivation from its own measurement.
3. **Find what to review**: `operations_from_recording` with the recording's
   digest, and with `transcript_version` set to the earlier version, returns
   the operations that version produced and the proposals still waiting. The
   corrections go through `correct_value` or `remove_relation`, as delicate
   proposals.

## An address that expires, instead of a key

Decided with ARC on 15 December 2026, and by E.D. on 28 November before that:
**the field app puts the audio in the node's bucket and hands the engine the
address of the data; the engine does not write to the bucket.**

The alternative was a service identity — a client of your own with read access
to the rooms' buckets. It was set aside for one reason: a key acts in nobody's
name. It works when nobody is there, and the node's register stops being able
to say which person had that audio read. An address starts from an ORCID every
time.

```
POST /v1/rooms/{room}/recordings/{ref}/address      (a role in that room)
{"engine": "arc-asr-offline", "seconds": 300}
→ {"ref": "sha256:…", "url": "…", "signed_by": "store" | "node",
   "engine": "arc-asr-offline", "expires_in": 300,
   "expires_at": "2026-12-15T10:05:00Z", "max_seconds": 3600}
```

The address lasts minutes — five when `seconds` is not given, and never less
than thirty seconds nor more than an hour (`max_seconds`) — is good for one object, and the release is written
down: who asked, for which engine, when, until when. Where the bytes sit on an
object store the address is **signed by the store**, and the audio never passes
through the node — an hour of recording should not travel through a server to
be transcribed. Where they sit on a volume (a field node) it is the node's own
address, carrying a pass that expires. `signed_by` says which, because a client
that cannot tell them apart will one day blame the wrong thing.

The node's own address answers **`Range` requests** (`206`, `Content-Range`,
and `Accept-Ranges: bytes` on every answer), so a long diary is read in pieces
instead of being held whole in the memory of a field node. An eight-second
command is sent in one go and nobody notices; an hour of dictation is a
different animal. There is no `If-Range` to send: the address names a digest,
and bytes with that digest are those bytes for good.

Nothing of yours writes to the store. A corrected transcript comes back through
the bucket's door, as a new version, with the person's token — the section
above.

## Finds, samples and bags

Two tools, three shapes, and the shapes are the field's own (E.D., 15 December
2026). A **single find** is an SF (or an RSF) of its unit, called by the number
on its tag. A **bag** is not a node at all: it is counts by container, class and
part on the unit it documents, the logic of the ICCD materials table reduced to
the trench. A **sample** is a `SampleNode` (CRMsci S13) tied by `sampled_from`
to a unit, a cut or a find — never to a virtual one.

«In unit 2501, record pottery bag P031 containing 12 sherds: 2 rims, 1 base and
9 body sherds» (A31) is the bag, one call per row:

```json
{"name": "record_find",
 "arguments": {"room": "basilica-iulia", "kind": "bag", "unit": "2501",
               "container": "P031", "count": 12, "find_class": "pottery"}}
→ {"proposed": "…", "risk": "normal", "applied": false,
   "readback": {"en": "Bag P031 of US 2501: 12 pottery."}}
```

The container is said once and lands on **every** row of the counts
(`data.container`), which is what the field record means by taking it from
another box of the sheet: two bags of the same unit are rows a reader can tell
apart, as the graph's own key does.

«A complete glass vessel is emerging in unit 2504. Record it as find F034 and
leave it in situ» (A34) is the single find:

```json
{"name": "record_find",
 "arguments": {"room": "basilica-iulia", "kind": "SF", "number": "F034",
               "unit": "2504", "object": "complete glass vessel",
               "recovery_state": "in_situ"}}
```

A notable piece taken out of a bag says which bag it came from
(`from_container`), and the bag's counts are not touched: whether the piece is
still counted there is the recorder's to say.

«Register sample S041 from unit 2601: 10 kilograms of sediment for flotation,
collected beside the southern section» (A37):

```json
{"name": "record_sample",
 "arguments": {"room": "basilica-iulia", "number": "S041", "unit": "2601",
               "weight": 10, "weight_units": "kg", "material": "sediment",
               "planned_analysis": "flotation",
               "position": "beside the southern section"}}
```

and «S045 is the control sample from outside the feature, in unit 2606; link it
to the same sampling group as S044» (A41) is the same tool with
`control_sample: "yes"` and `sampling_group: "G-S044"`.

**What gets written is s3Dgraphy's shape, not this server's.** The library
renders these verbs already (`s3dgraphy.sampling`); a tool runs it on a working
copy of the few nodes the operation touches and proposes the difference as the
node's ordinary operations. So the refusals are the library's too, in its own
words — a sample from a virtual unit is refused there, where the datamodel
lives, and the sentence travels back whole.

**Who took the sample is an author of this room**, named by their ORCID or by
their name, and the tool refuses a name it does not know rather than writing a
sample with no hand behind it: a name that falls between a sentence said and a
record written is worse than a refusal, because nobody looks for it. The author
is an EM node (`author`); `E21 Person` is what the RDF projection makes of it.

A quantity said **not measured** stays empty and is written in the
observations: an empty box and a box that says «not measured» are two different
statements, and the second is the one an archaeologist meant.

A count that was already written and now says something else makes the proposal
**delicate**: it changes what is written, and that is confirmed with an
explicit gesture, never by voice.

## Things to do

«Inspect the east section before continuing». A thing to do organises the work;
it does not document the site, so it is **not in the study** (E.D., 15 December
2026). It lives where the room's messages live — volatile, outside the boundary
of what gets published — with three things more: the unit it is about, the day
it is for, and whether it is done.

```
list_todos   {"room": "…", "open_only": true}      (a role in that room)
add_todo     {"room": "…", "said": "…", "about": "<unit id>", "due": "2026-12-16"}
GET /v1/rooms/{room}/todos?open_only=true
```

`add_todo` proposes, like every verb that comes from a voice or a model: a
person in the room confirms, and the thing to do is theirs. Ticking it off
changes a field instead of deleting the message — tomorrow somebody will want
to know that it was to be done, and was done.

## The recordings of a room

```
GET /v1/rooms/{room}/recordings        (a role in that room)
→ {"room": "…", "recordings": [{"ref": "sha256:…", "graph_id": "…", "name": "…",
     "mode": "diary", "by": "0000-…", "at": "…", "duration_seconds": 420,
     "media_type": "audio/…", "size": …, "held": true,
     "units": [{"id": "US1", "node_type": "US", "name": "US 1"}],
     "transcripts": [{"engine": "arc-asr-offline", "version": 1, "checksum": "…"}],
     "addresses_released": 2}]}
```

`held` says whether this node holds the bytes of the recording. What a person
may see in that room, and nothing else. It is the diary's list
for the field app, and the list a reviewing tool can open: pick a recording,
ask for its address, read it.

**The mode is declared, never guessed.** `command` is the short one — spoken,
read back, confirmed before anything touches the graph — and `diary` is the
long one, kept in the bucket and transcribed offline. A recording whose act
does not say which it was reads `unknown` here: the node would rather say it
does not know.

The same two reads are MCP tools, for an assistant that works inside a room:
`list_recordings` and `recording_address`, both read-only.

## Feedback on the phrasebook

A phrase of the phrasebook is `proposed` until somebody has said it to a
microphone, in a real room, and seen whether the node understood. That comes
back here:

```
POST /v1/phrasebook/feedback
{"phrase_id": "A21:it", "worked": false, "note": "it heard another unit",
 "room": "basilica-iulia", "text": "what was actually said"}
```

Kept beside the phrases themselves rather than in a room's graph: a phrase that
fails is a fact about the vocabulary, not about the excavation. A phrase the
node has never heard of is kept too, and said so (`phrase_known: false`) —
that is exactly what the task force wants to see. `GET
/v1/phrasebook/feedback.csv` exports it with the phrasebook's own columns, and
**no names**: the person is their ORCID, which is a public identifier they
chose.

> While ARC's own documentation is being written, the dev stack carries a
> fake of the two speech services, behind a compose profile that is off by
> default: [the shape it answers with](ARC-SPEECH-MOCK.md), provisional by
> construction.

## Transcription engines and the count

A transcription that streams does not pass through the node's switchboard:
`/v1/ask` is question and answer. The engine goes on the node's list of models
with the role `transcription` (`dev-stack/models.yaml`, `runs_at: partner` for
an engine on a partner's platform), and the client then counts what it used
directly:

```
POST /v1/ask/usage
{"model": "arc-asr", "role": "transcription", "seconds": 42.5, "room": "basilica-iulia"}
```

An engine that runs `at: partner` is not a third party's service and asks for
no consent, and it is not this node either: what is sent leaves the node and
stays within the project's infrastructure, which is what the answer's `caveat`
says in so many words.

The use is counted by the ORCID of the token, the room, the engine and the
role, in the same ledger as every call. The engine must be on the node's list,
so that its standing (sovereign or signalled) is the node's and not the
client's word. Everybody reads their own count with `GET /v1/ask/usage`.
