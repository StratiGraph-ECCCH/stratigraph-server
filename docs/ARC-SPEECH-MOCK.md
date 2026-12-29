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

## From the fake to the real engine (28 December 2026)

ARC's streaming engine is real now, and StratiField 1.6.0.dev15 speaks its
protocol (`ws://HOST:8020/ws?token=…`, `stratigraph-stratifield` commit
39cbf8f). On the development Mac it runs in ARC's own compose project,
`stratigraph-asr/streaming-asr`, container `streaming_asr-litserve-latest`,
port 8020 on the host; the dev stack's StratiField reaches it as
**`host.docker.internal`**, which colima already resolves inside every
container. No `extra_hosts`: under colima `host-gateway` is Docker's bridge in
the VM, not the Mac.

The dev compose passes the variables through and leaves them all **empty by
default**; empty counts as absent, so a `.env.dev` that says nothing gives the
stack it had before. To switch, write in `.env.dev` (the block is in
`.env.dev.example`, commented):

```bash
EM_STRATIFIELD_ARC_STREAM_URL=ws://host.docker.internal:8020/ws
EM_STRATIFIELD_ARC_TOKEN=<SERVER_TOKEN of stratigraph-asr/streaming-asr/.env>
EM_STRATIFIELD_ARC_ENGINE=arc-streaming-asr
# EM_STRATIFIELD_ARC_COMMAND_MODE=rec    (the default: a CPU engine)
```

then recreate the `stratifield` service when the stack is free. The token is a
secret of the node: `.env.dev` only, never a versioned file.

**Streaming real, offline fake.** ARC's offline engine is built on CUDA and
does not run on the Mac, so the diary stays on this page's fake: start it as
above, then `EM_STRATIFIELD_ARC_OFFLINE_URL=http://arc-asr-mock:8000/transcribe`
and `EM_STRATIFIELD_ARC_OFFLINE_MOCK=1`. The two switches are separate
(`EM_STRATIFIELD_ARC_STREAM_MOCK`, `EM_STRATIFIELD_ARC_OFFLINE_MOCK`);
`EM_STRATIFIELD_ARC_MOCK=1` remains the shortcut for both.

**On Linux (the class-C full node, Docker Engine in WSL, 29 December 2026).**
`host.docker.internal` does not exist by itself there: set
`EM_STRATIFIELD_HOST_ALIAS=host.docker.internal` in `.env.dev` and the
`stratifield` service maps it to `host-gateway`, so the Mac's addresses hold
(`ws://host.docker.internal:8020/ws`, `http://host.docker.internal:5011`).
Leave it unset under colima. The real diary on 5011 is reached that way only
if ARC's offline service listens towards Docker's bridge too, not just on
`127.0.0.1`; otherwise the other road is to put StratiField on ARC's network
and call the backend by name.

**The real diary by name (class C, 29 December 2026).** On the class-C node
ARC's diary backend listens only on the host's `127.0.0.1:5011`, so
`host.docker.internal` does not reach it. StratiField joins the network of
ARC's compose project and calls the backend by container name, on the
container's port:

```bash
EM_STRATIFIELD_EXTRA_NETWORK=stratigraph-diario_default
EM_STRATIFIELD_ARC_OFFLINE_URL=http://stratigraph-diario-backend-1:5000
```

With the variable set and the network present, `./fcn-up.sh` adds
`dev-stack/docker-compose.extra-network.yml`, which declares the `stratifield`
service on that network as an external one: the link comes back every time
compose recreates `em-dev-stratifield` (done by hand with
`docker network connect` it vanished). The default network keeps its name,
`em-dev_default`. Empty, the file is not added and the rendered compose is
identical to before. After the start, `sg_connect_extra_network` in
`platform.sh` checks: «already on the network» when the file did its job, or the
`docker network connect` to give when the network was missing (ARC off, or not
installed) — then the file is left out, because an external network that is
missing makes the **whole** `up` fail, and the node starts anyway.

One service by hand keeps the network only with the same file:

```bash
docker compose --env-file .env.dev -f docker-compose.dev.yml \
  -f docker-compose.extra-network.yml up -d stratifield
```

Why a file of its own and not a line in the dev compose: compose cannot declare
a network only when a variable is set. Making ARC's backend listen beyond
`127.0.0.1` would remove the need for either; that is ARC's compose to change,
not this one.

**The version that knows these variables.** `EM_STRATIFIELD_ARC_TOKEN` and
`EM_STRATIFIELD_ARC_COMMAND_MODE` arrive with StratiField `1.6.0-dev.18`; the
dev.13 had the ARC client without them. The images road
(`docker-compose.images.yml`) is pinned to dev.18 since 29 December 2026, and
it needs no line of its own for the voice: it sits on top of the dev compose,
which merges `environment` and `extra_hosts` service by service, so the
`EM_STRATIFIELD_ARC_*` variables, the two `*_MOCK` switches and
`EM_STRATIFIELD_HOST_ALIAS` reach StratiField on both roads.

**The fake stays.** It is what the tests and the smoke runs talk to, on a
machine without ARC's engine and without its token. The real engine does not
replace it there; it replaces it on the node where somebody speaks.

## The two lives of the audio (E.D., 28 December 2026)

* **The diary lives in the bucket**, and ARC reads it from there through the
  node's expiring address. ARC's copy is deleted once the transcript is made:
  the bucket keeps the audio, the engine keeps nothing.
* **Commands are flying copies** and are not kept: the short audio of a
  command goes to the engine, comes back as text to be confirmed, and that
  is all it is for. This is the rule; whether every client already follows it
  is checked on the client's side, not here.

**Changed on 29 December 2026 (E.D.): in the project phase commands are kept
too.** For about the next eighteen months, the node keeps the audio of
commands and diary in a **voice archive** beside the rooms (`app/voice_archive.py`,
`POST /v1/voice/archive`), with the transcript, the phrase recognised, the
outcome (confirmed, corrected, cancelled), the engine and the date, to see
where the system goes wrong. Not in a room's graph, not under a name or an
ORCID: a speaker code instead, so the data are pseudonymous, **not
anonymous** — a voice identifies who speaks. Each object carries its own
expiry (24 rolling months by default) and the node deletes it then. Two
switches, both on by default: the node's (`PUT /v1/admin/voice-archive`) and
the person's consent (`PUT /v1/me/voice-consent`), read at every recording.
ARC's own copy is still deleted after the transcript: what is kept, the node
keeps. The text the client shows to whoever speaks is on the node,
`GET /v1/voice/disclaimer`, and is a draft until the project's ethics work
and CNR's data protection officer approve it. See REST-API, «The voice
recordings the node keeps».
