# Feedback on the AI tools — the contract

*1 January 2027. Asked by E.D. on 29 December 2026 (T7.3, WP4). For StratiField
and EMStudio; ARC and the phrasebook task force read the export.*

When StratiField transcribes a spoken command and then proposes the action it
understood, the person can give a **thumb up** or a **thumb down**, with an
**optional comment**, when it worked and when it did not. The same holds for
every mechanism in which an AI is involved and a person sees a result they can
call right or wrong. The node collects all of it **in one place**
(`app/ai_feedback.py`), beside the rooms and never inside them: a feedback says
how a tool worked, not what is in a stratigraphic unit.

The phrasebook feedback of 15 December 2026 (`POST /v1/phrasebook/feedback`) is
now the mechanism `voice.understand` of this same store. Its route still answers
as before.

## 1 · What can be judged: the mechanisms

A closed list, like the roles of the models: a seventh is a decision, not a
typo.

| mechanism | what the person judges | what the feedback is tied to (`ref`) |
|---|---|---|
| `voice.transcription` | what the speech engine heard: were the words right? | the kept recording (`archive`: `va-…`), or a room's recording (`recording`: `sha256:…`) and its `transcript_version`; `text` = what was heard |
| `voice.understand` | the action the node (or StratiField) understood from the words: was it the right command? | the `proposals` born from it, the `phrase` recognised, the `path` (`rules` / `llm`), the model `call` when the path is `llm`, the `archive` entry of the audio |
| `ask` | an answer of `POST /v1/ask`, any role (translation, sheet and commands, long reasoning…) | the `call`: the `call_ref` of the answer |
| `assistant.proposal` | a proposal an assistant made through the node's MCP surface | the `proposals` |
| `extraction` | something StratiMiner (or another tool) extracted with a model and deposited | the `asset` (`sha256:…`) and the `call` its provenance names |
| `image.reading` | a description of an image made by a model | the `call` (role `image_reading`) and the `asset` |

Confirming or throwing away a proposal already tells the node something; a
thumb is different. It says *why*, it can be given on something that is never
confirmed (a transcription), and it can be given when the action was confirmed
anyway.

## 2 · The node's card: where to show the thumbs

`GET /v1/node` (public) carries:

```json
{
  "ai_feedback": {
    "on": true,
    "mechanisms": ["voice.transcription", "voice.understand", "ask",
                   "assistant.proposal", "extraction", "image.reading"],
    "submit": "/v1/ai-feedback",
    "mine": "/v1/me/ai-feedback",
    "comment_max": 2000,
    "comment_required": false,
    "verdicts": ["up", "down"],
    "pseudonymous": true,
    "anonymous": false
  }
}
```

**A client shows the thumbs only for the mechanisms listed.** `on: false` gives
an empty `mechanisms`. No `ai_feedback` block (an older node): show no thumbs.
`GET /v1/health` says `capabilities.ai_feedback: true` on a node that has the
route.

## 3 · Giving a feedback: `POST /v1/ai-feedback`

Signed, with the bearer of every other call. JSON:

```json
{
  "mechanism": "voice.understand",
  "verdict": "down",
  "comment": "it created 106, I said 105",
  "ref": {
    "archive": "va-20270101T091403Z-3fa2c1d09b7e",
    "proposals": ["p_81f2"],
    "phrase": "F01.create_unit.it.3",
    "path": "rules",
    "text": "crea l'unità 105 nell'area B"
  },
  "engine": "arc-asr",
  "engine_version": "2026.12",
  "phrasebook_version": "0.9.2",
  "language": "it",
  "room": "scavo-2026",
  "client": "stratifield/0.9"
}
```

| field | required | meaning |
|---|---|---|
| `mechanism` | yes | one of §1 |
| `verdict` | yes | `up` or `down` (`true` / `false` are read as up / down) |
| `comment` | **no** | at most 2000 characters. **A feedback without a comment is a feedback.** It is free text: whatever the person writes is kept as written |
| `ref` | no, but say it | the object judged. Keys: `archive`, `recording`, `transcript_version`, `proposals` (a list, at most 50), `call`, `phrase`, `asset`, `path` (`rules` / `llm`), `text` (at most 1000 characters: the words heard or said) |
| `engine`, `engine_version` | no | the engine or model, and its version, as the client knows them |
| `phrasebook_version` | no | for `voice.*`, the node's current one when missing |
| `role`, `tool`, `language` | no | the model's role, the family tool, the language |
| `room` | no | the room it happened in. Naming a room takes a role in it (403), and a room that does not exist is 404 |
| `client` | no | who sends, for the people who read the picture |

Answer **`201`**: the record as written, with its `id` (`fb-…`), the
pseudonymous `speaker`, `at`, `checks`, and `replaced`.

**The same person on the same object changes their feedback, it does not add
one.** Same `mechanism`, same object — the keys of `ref` that name something
the node holds: `archive`, `recording` + `transcript_version`, `proposals`,
`call`, `asset` — and the second thumb replaces the first, `replaced: true`,
same `id`. `phrase`, `path` and `text` describe, they do not identify: ten
tries of the same phrase are ten feedbacks. A feedback with no object always
adds.

**What the node checks.** Strict on the shape: an `archive` id is `va-…`, a
digest is `sha256:<64 hex>`, `path` is `rules` or `llm`; anything else is
`400` with the reason. Open on the content: a `call` the node does not remember,
a `phrase` it does not know, an `archive` entry that has expired are kept and
**marked** (`checks.call_known`, `checks.phrase_known`, `checks.archive_known`),
because refusing the feedback of a real person would lose it. When the `call`
is one the node remembers, `engine`, `role` and `sovereign` are **the
receipt's**, not the client's word.

Errors: `400` a shape that does not hold; `403` a room without a role in it;
`404` a room that does not exist; **`409`** the node does not collect feedback
now, or not on this mechanism (`detail` says which) — the client hides the
thumbs and reads the card again; `507` the node's ceiling
(`EM_AI_FEEDBACK_MAX`, 200 000) is reached.

## 4 · Changing it, taking it back, forgetting it

```
PATCH  /v1/ai-feedback/{id}   {"verdict": "up"}  or  {"comment": "…"}   → 200 the record
DELETE /v1/ai-feedback/{id}                                              → 200 {"removed": id}
GET    /v1/me/ai-feedback                                                → 200 {"total", "feedback": […]}
DELETE /v1/me/ai-feedback                                                → 200 {"forgotten": n, "ids": […]}
```

Only who gave the feedback (the same speaker) or somebody who looks after the
node changes or removes it: `403` otherwise, `404` when it is not there.
`DELETE /v1/me/ai-feedback` is **the deletion on request**: every feedback the
person gave on this node, now. A node manager does the same for somebody who
asks them: `DELETE /v1/admin/ai-feedback/people/{orcid}`.

## 5 · Who gave it: pseudonymous, not anonymous

No ORCID and no name is written. The person is a `speaker` code (`spk-…`):
an HMAC of the iD with a secret kept in the node's register, **the same rule
and the same code as the voice archive**, so that a feedback on a
transcription and the recording it is about carry the same speaker. Whoever
holds only an export cannot get back to the person; the node, which holds the
secret, can — that is what makes the deletion on request possible, and why
these data are **pseudonymous, not anonymous**. A comment is free text and may
say more than it should. Say so on the page where it is written.

The room is kept on the node, to read the picture per excavation, and it
**leaves with the exports** (decision of E.D., 1 January 2027): without the room
nobody knows what the feedback is about. The person is still only the
pseudonymous `speaker`, never the ORCID.

## 6 · The picture, for the people who run the node

```
GET /v1/admin/ai-feedback            the switch, the mechanisms, the picture
GET /v1/admin/ai-feedback/summary    ?mechanism=&since=&until=&room=&last=20
GET /v1/admin/ai-feedback/entries    ?mechanism=&verdict=&speaker=&room=&engine=&phrase=&since=&until=&with_comment=
PUT /v1/admin/ai-feedback            {"enabled": false}  or  {"mechanisms": ["voice.understand", "ask"]}
```

The summary counts, **per mechanism**, `up`, `down`, `comments`, `total` and
`up_share`; **per version** — mechanism, `engine`, `engine_version`,
`phrasebook_version` — the same with the `first` and `last` day (the trend: a
new version that gets more thumbs down shows up); and the latest comments.
Operators only. The node console has a page for it, «AI feedback».

Both switches are on by default, for the project's collection phase.

## 7 · The export, for the phrasebook task force and ARC

```
POST /v1/admin/ai-feedback/export
{"purpose": "phrasebook-task-force", "mechanism": "", "verdict": "",
 "since": "", "until": "", "phrase": "", "with_audio": true}
→ 200 application/zip
  feedback.csv, feedback.jsonl     one row per feedback, with its room, no ORCID
  audio/<va-id>.<ext>              the recordings the feedback names
  audio-manifest.csv               the voice archive's manifest for them
  README.txt
```

The recordings go **only where the speaker's consent is on** now, taken by the
voice archive's own export (`voice_archive.bundle_audio`); a feedback whose
recording stays behind keeps an empty `audio_file`. Every export is written in
the voice archive's register of exports (`GET /v1/admin/voice-archive/exports`)
with `what: "ai-feedback"`, who, when, for what, which feedback and which
recordings. `purpose` is required. Headers: `X-EM-Export-Count` (feedback),
`X-EM-Export-Audio` (recordings).

`GET /v1/phrasebook/feedback.csv` remains, for the task force's old habit: the
`voice.understand` feedback that name a phrase or the words said, with the
phrasebook's columns. Since 1 January 2027 its person column is `speaker`, not
the ORCID, and it keeps the `room` column.

## 8 · The phrasebook feedback, inside

`POST /v1/phrasebook/feedback` (`phrase_id`, `text`, `language`, `worked`,
`note`, `room`, `tool`, `engine`) writes a `voice.understand` feedback with
`ref.phrase` and `ref.text`; `worked: null` is kept as a feedback without a
verdict. The answer adds `id` and `mechanism`, so the client can change it with
`PATCH /v1/ai-feedback/{id}`. It answers `409` when the node has switched
`voice.understand` off. It no longer needs `EM_PHRASEBOOK_DIR`.

The rows of the old `feedback.jsonl` in that folder are imported **once**, with
the speaker instead of the ORCID. The file itself is left where it was, as it
was: it still carries ORCIDs, and deleting it is the node manager's decision
(the console says so).

## 9 · Not on the MCP surface

The MCP surface is where an assistant works in a room. A thumb is a **person's**
gesture about what a tool did; a tool there would let a model grade its own
work, or another model's, in a person's name. So there is no MCP tool for it.

## What StratiField does with it (to be built on StratiField's side)

- Reads `ai_feedback` from the card with the rest of it; no block, or the
  mechanism not listed: no thumbs.
- After a transcription (`voice.transcription`) and after the proposed action
  (`voice.understand`), two thumbs and a field for an optional comment, whether
  the person confirmed, corrected or cancelled.
- Sends `ref.archive` when the recording was deposited in the voice archive,
  `ref.proposals` when proposals were born, `ref.call` when the path was `llm`.
- A `409` hides the thumbs until the card is read again.
