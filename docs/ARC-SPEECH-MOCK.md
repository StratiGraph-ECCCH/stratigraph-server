# The ARC speech services, as the dev stack fakes them — PROVISIONAL

> **This page is a placeholder and says so.** ARC is writing the documentation
> of its two speech services and bringing the code into the project's GitHub
> organisation (Kosmas Kritsis, T7.3 meeting of 15 December 2026: about a week,
> with iterations until the end of January). **When that document arrives, this
> one goes.** What is written here is the shape the dev stack's fake answers
> with, so that the round — field app → node → engine → transcript — can be
> walked before the real engines exist.

## Two services, not one

Decided at the meeting: streaming and offline stay **two separate services**,
two Docker images, both Whisper, both ARC's. The interface of ATRIUM is not
reused as it stands; the user experience belongs to the field app, and the
interpretation of what was said stays in the node.

The fake lives in `dev-stack/arc-asr-mock/`, is declared in a compose file of
its own, and runs **only when asked for**, twice over:

```
cd dev-stack
docker compose -f docker-compose.dev.yml -f docker-compose.arc-mock.yml \
       --profile arc up -d arc-asr-mock
```

The file has to be named and the profile has to be asked for. Both locks are
on purpose. A fake left running by accident is worse than an absent service:
it makes a test pass that the real thing would fail. `GET /health` answers
`{"mock": true, …}` — if that field is there, nothing real is being measured.

Its own file also keeps the images road clean: `docker-compose.images.yml`
promises a node that starts from published images alone, and two tests hold
that promise to it. The fake builds from source and has no published image,
and should not have one: it is a bench, not an engine.

## Offline (REST): it reads an address, never the bytes

```
POST /transcribe
{"url": "https://node/v1/rooms/{room}/recordings/{ref}/bytes?pass=…",
 "language": "it"}
→ {"engine": "…", "language": "it", "text": "…",
   "segments": [{"start": 0.0, "end": 0.3, "text": "US"}, …],
   "read_from": "…"}
```

The address comes from `POST /v1/rooms/{room}/recordings/{ref}/address` and
expires in minutes (see `docs/MCP.md`). The engine never writes to the store: a
corrected transcript comes back through the bucket's door, as a new version,
with a person's token.

## Streaming (WebSocket): partials, then one final

```
WS /stream
← {"text": "…"}                       (what is being said, in the fake)
→ {"type": "partial", "text": "US"}
→ {"type": "partial", "text": "US 105"}
→ {"type": "final", "text": "US 105 …", "segments": [...]}
```

Short commands are read back and confirmed before anything touches the graph,
so the final is what the field app shows for confirmation — the partials are
only for the eye.

## What the node expects to be told, whoever the engine is

Two things, and they are the ones that make a transcript citable later:

* the **engine's id**, as it stands on the node's list of models
  (`dev-stack/models.yaml`, role `transcription`), so that its standing —
  sovereign or merely signalled — is the node's word and not the client's;
* the **word timings**, because a correction at the desk is read against the
  audio, and without them the person has to listen to the whole thing again.
