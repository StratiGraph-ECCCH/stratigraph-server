"""THE SWITCHBOARD: a client asks for a ROLE, the node picks the model.

Second step of the AI part (E.D., 30 November 2026). The node does not run
models — they run where they run, Ollama on somebody's laptop, a partner's
platform for the institutional node. What lives here is: **who may be asked
what, with which key, and the count**.

**A role, not a name.** A client says «sheet_and_commands» and the node
answers with whatever covers that role here and now, sovereign first
(`models_catalog.for_role`). A client may name a model, if it is on the node's
list. The answer always says **who answered** — id, where it ran, whether it
was sovereign — because a sentence whose origin nobody can tell is a sentence
nobody can cite.

**One interface, OpenAI-compatible** (`POST {endpoint}/chat/completions`): the
one StratiField already speaks and the one Ollama, llama.cpp and vLLM offer.
The HTTP client is `urllib.request`, like `app/auth.py`, `app/keycloak_admin.py`
and `app/node_health.py`: a POST with a JSON body needs no new dependency.

**The keys are the node's** and are read from its secrets
(`EM_MODEL_KEY_<PROVIDER>`). They never appear in an answer, in an error, in
the manifest or in the logs.

**Counted always, limited rarely.** Every call is counted by ORCID, room,
model, role and sovereign/external — calls, tokens when the provider declares
them, seconds, and failures apart. Counted even when everything is local,
because that is how a person knows how much they ask and how the node's
manager knows whether it holds. Limits belong where there is real spending,
which is the external services of step 4.

**External services are step 4.** If the only candidate for a role is
`external`, this module says so instead of calling it: the warning before the
call, the provenance in the DTC and the count of what is spent are born
together, and a call that leaves before they exist is not an advance, it is a
hole.
"""

from __future__ import annotations

import json
import os
import pathlib
import threading
import time
import urllib.error
import uuid
import urllib.request
from typing import Any, Dict, List, Optional, Protocol

from . import models_catalog

#: how long we wait for a model, in seconds. A small model on a laptop answers
#: in a few; a big one on a cold start can take a minute.
DEFAULT_TIMEOUT = 60

#: the most we send in one go, so a client cannot turn the node into a pipe
MESSAGE_MAX_CHARS = 100_000


class SwitchboardError(Exception):
    """Something the caller can fix. Carries the sentence and the HTTP status
    the door should answer with, so the refusal is written once, here.

    `warning` carries the same thing in pieces, for a client that wants to
    build its own dialog instead of showing the sentence: a refusal a person
    has to act on should not have to be parsed out of prose.
    """

    def __init__(self, status: int, message: str,
                 warning: Optional[Dict[str, Any]] = None) -> None:
        super().__init__(message)
        self.status = status
        self.message = message
        self.warning = warning or {}


# ── il conto, come il magazzino delle prenotazioni ───────────────────────────

class UsageStore(Protocol):
    """One record per day: ``{chiave: conteggio}``."""

    def get(self, day: str) -> Optional[Dict[str, Any]]: ...

    def put(self, day: str, records: Dict[str, Any]) -> None: ...

    def days(self) -> List[str]: ...


class InMemoryUsageStore:
    """Trials and portable. Dies with the process — and the count with it,
    which is why a real node configures a directory."""

    def __init__(self) -> None:
        self._data: Dict[str, str] = {}
        self._lock = threading.Lock()

    def get(self, day: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            raw = self._data.get(day)
        return json.loads(raw) if raw is not None else None

    def put(self, day: str, records: Dict[str, Any]) -> None:
        blob = json.dumps(records, sort_keys=True, ensure_ascii=False)
        with self._lock:
            self._data[day] = blob

    def days(self) -> List[str]:
        # the receipts live under `<day>.calls` and the jobs under `jobs` in
        # the same store: they are records about days, not days of their own
        with self._lock:
            return sorted(k for k in self._data
                          if not k.endswith(".calls") and k != "jobs")


class DirectoryUsageStore:
    """A directory of `<day>.usage.json`, written atomically. One file per day
    so that a year of counting is a year of small files, and a day can be read
    without reading the rest."""

    def __init__(self, root: str) -> None:
        self.root = pathlib.Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, day: str) -> pathlib.Path:
        safe = "".join(c if c.isalnum() or c in "-." else "_" for c in day)
        return self.root / f"{safe}.usage.json"

    def get(self, day: str) -> Optional[Dict[str, Any]]:
        path = self._path(day)
        if not path.is_file():
            return None
        return json.loads(path.read_text(encoding="utf-8"))

    def put(self, day: str, records: Dict[str, Any]) -> None:
        path = self._path(day)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(records, ensure_ascii=False, indent=1,
                                  sort_keys=True), encoding="utf-8")
        tmp.replace(path)

    def days(self) -> List[str]:
        return sorted(name for name in
                      (p.name[: -len(".usage.json")]
                       for p in self.root.glob("*.usage.json"))
                      if not name.endswith(".calls") and name != "jobs")


def usage_store_from_env(environ: Optional[Dict[str, str]] = None) -> UsageStore:
    env = environ if environ is not None else os.environ
    directory = (env.get("EM_USAGE_DIR") or env.get("EM_ACL_DIR")
                 or env.get("EM_SNAPSHOT_DIR"))
    if directory:
        return DirectoryUsageStore(directory)
    return InMemoryUsageStore()


def describe(store: UsageStore) -> str:
    return {
        "InMemoryUsageStore": "memory (not durable — the count dies with the process)",
        "DirectoryUsageStore": "directory (beside the ACLs)",
    }.get(type(store).__name__, type(store).__name__)


def _today() -> str:
    return time.strftime("%Y-%m-%d", time.gmtime())


class Ledger:
    """What was asked of which model, by whom, for which room.

    The key is the five facts together — person, room, model, role, standing —
    so that «how much does this node spend outside» and «how much does this
    person ask» are both one sum over the same records.
    """

    def __init__(self, store: UsageStore) -> None:
        self.store = store
        self._lock = threading.Lock()

    @staticmethod
    def key(person: str, room: str, model: str, role: str, sovereign: bool) -> str:
        return "|".join([person or "-", room or "-", model or "-", role or "-",
                         "sovereign" if sovereign else "signalled"])

    def note(self, *, person: str, room: str, model: str, role: str,
             sovereign: bool, seconds: float, tokens_in: int = 0,
             tokens_out: int = 0, failed: bool = False,
             day: Optional[str] = None) -> Dict[str, Any]:
        """Count one call — a failed one too: a model that does not answer is
        still a model somebody waited for."""
        when = day or _today()
        with self._lock:
            records = self.store.get(when) or {}
            row = records.setdefault(
                self.key(person, room, model, role, sovereign),
                {"calls": 0, "failed": 0, "tokens_in": 0, "tokens_out": 0,
                 "seconds": 0.0})
            row["calls"] += 1
            row["failed"] += 1 if failed else 0
            row["tokens_in"] += int(tokens_in or 0)
            row["tokens_out"] += int(tokens_out or 0)
            row["seconds"] = round(float(row["seconds"]) + float(seconds), 3)
            self.store.put(when, records)
            return dict(row)

    def rows(self, *, day: Optional[str] = None, person: str = "") -> List[Dict[str, Any]]:
        """The counts of a day, as a list a person can read. With `person`,
        only that person's: everybody reads their own."""
        when = day or _today()
        records = self.store.get(when) or {}
        out: List[Dict[str, Any]] = []
        for key, row in sorted(records.items()):
            who, room, model, role, standing = key.split("|")
            if person and who != person:
                continue
            out.append({"person": who, "room": room, "model": model,
                        "role": role, "sovereign": standing == "sovereign",
                        **row})
        return out


# ── i lavori: un recinto per un giro, non un budget mensile ──────────────────

#: Un lavoro aperto e dimenticato non resta aperto per sempre.
JOB_TTL_SECONDS = 7 * 24 * 60 * 60


class Jobs:
    """A declared piece of work, with a ceiling it cannot pass.

    E.D., 30 November 2026: «for StratiMiner the ceiling is PER JOB: before it
    starts, the switchboard estimates the cost of the round and asks *shall I
    go on?*. A monthly budget is a surprise that arrives on the wrong day.»

    The **estimate** and the question belong to whoever knows the round and
    has the person in front of them. What the node owes is the **fence**: a
    job declared with its ceiling, a count that goes down with every call, and
    a clear refusal when the round has spent what it had — so a job that goes
    wrong stops itself instead of being discovered at the end of the month.
    """

    def __init__(self, store: UsageStore) -> None:
        self.store = store
        self._lock = threading.Lock()

    def _read(self) -> Dict[str, Any]:
        record = self.store.get("jobs") or {}
        return record if isinstance(record, dict) else {}

    def _alive(self, record: Dict[str, Any], now: float) -> Dict[str, Any]:
        return {jid: job for jid, job in record.items()
                if float(job.get("expires") or 0) > now and not job.get("closed")}

    def open(self, *, name: str, person: str, what: str = "",
             max_calls: int = 0, max_tokens: int = 0) -> Dict[str, Any]:
        if max_calls <= 0 and max_tokens <= 0:
            raise SwitchboardError(
                400, "a job needs a ceiling: `max_calls`, `max_tokens`, or "
                     "both. A job without one is not a fence, it is a hope")
        now = time.time()
        job = {"id": uuid.uuid4().hex[:16], "name": str(name or "")[:120],
               "what": str(what or "")[:500], "person": person,
               "max_calls": int(max_calls), "max_tokens": int(max_tokens),
               "calls": 0, "tokens": 0, "since": now,
               "expires": now + JOB_TTL_SECONDS, "closed": False}
        with self._lock:
            record = self._alive(self._read(), now)
            record[job["id"]] = job
            self.store.put("jobs", record)
        return dict(job)

    def get(self, job_id: str) -> Optional[Dict[str, Any]]:
        job = self._alive(self._read(), time.time()).get(str(job_id))
        return dict(job) if job else None

    def mine(self, person: str, *, everybody: bool = False) -> List[Dict[str, Any]]:
        jobs = self._alive(self._read(), time.time()).values()
        return sorted((dict(j) for j in jobs
                       if everybody or j.get("person") == person),
                      key=lambda j: j.get("since") or 0)

    def close(self, job_id: str) -> bool:
        with self._lock:
            record = self._read()
            job = record.get(str(job_id))
            if not job:
                return False
            job["closed"] = True
            self.store.put("jobs", record)
            return True

    def room_left(self, job_id: str, person: str) -> Dict[str, Any]:
        """The job, if this person may spend from it and it has room left.

        Raises :class:`SwitchboardError` with the sentence otherwise — the
        refusal says what the ceiling was and what has been spent, because
        «quota exceeded» tells somebody nothing about what to do next.
        """
        job = self.get(job_id)
        if not job:
            raise SwitchboardError(
                400, f"{job_id!r} is not an open job of this node: open one "
                     f"with POST /v1/ask/jobs, or leave `job` out")
        if job["person"] != person:
            raise SwitchboardError(
                403, "that job belongs to somebody else: a ceiling is spent by "
                     "whoever declared it")
        if job["max_calls"] and job["calls"] >= job["max_calls"]:
            raise SwitchboardError(
                429, f"the job {job['name']!r} has made its {job['max_calls']} "
                     f"calls: it stops here. Open another job with a new "
                     f"ceiling if the round is worth going on with")
        if job["max_tokens"] and job["tokens"] >= job["max_tokens"]:
            raise SwitchboardError(
                429, f"the job {job['name']!r} has spent its "
                     f"{job['max_tokens']} tokens ({job['tokens']}): it stops "
                     f"here. Open another job with a new ceiling if the round "
                     f"is worth going on with")
        return job

    def spend(self, job_id: str, *, calls: int = 1, tokens: int = 0) -> Optional[Dict[str, Any]]:
        with self._lock:
            record = self._read()
            job = record.get(str(job_id))
            if not job:
                return None
            job["calls"] = int(job.get("calls") or 0) + int(calls)
            job["tokens"] = int(job.get("tokens") or 0) + int(tokens)
            self.store.put("jobs", record)
            return dict(job)


# ── la chiamata ──────────────────────────────────────────────────────────────

def key_for(provider: str, environ: Optional[Dict[str, str]] = None) -> str:
    """The node's key for a provider, from the node's secrets. Never logged,
    never returned, never read from the manifest."""
    env = environ if environ is not None else os.environ
    name = "".join(c if c.isalnum() else "_" for c in (provider or "")).upper()
    return (env.get(f"EM_MODEL_KEY_{name}") or "").strip() if name else ""


def choose(role: str, wanted: str = "",
           environ: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """Which model answers this role here and now — sovereign first.

    Raises :class:`SwitchboardError` with the sentence, so that every refusal
    is written in one place and the door only has to repeat it.
    """
    if role not in models_catalog.ROLES:
        raise SwitchboardError(
            400, f"{role!r} is not a role this node knows: ask for one of "
                 f"{', '.join(models_catalog.ROLES)}")
    try:
        candidates = models_catalog.for_role(role, environ)
    except (OSError, models_catalog.ModelsListError) as exc:
        raise SwitchboardError(
            503, f"this node's list of models cannot be read, so it cannot "
                 f"choose one: {exc}") from None
    if wanted:
        candidates = [c for c in candidates if c["id"] == wanted]
        if not candidates:
            raise SwitchboardError(
                400, f"{wanted!r} is not on this node's list for the role "
                     f"{role!r}: ask GET /v1/models for what there is")
    if not candidates:
        raise SwitchboardError(
            503, f"this node offers no model for {role!r}: its manager adds "
                 f"one to the node's list of models")
    # SOVRANI DAVANTI, sempre: `for_role` li ordina già così. Un servizio di
    # terzi si usa quando è l'unico che copre il ruolo, o quando il cliente lo
    # nomina — e in tutti e due i casi lo si dice prima (vedi `warning_for`).
    chosen = candidates[0]
    if not chosen.get("endpoint"):
        raise SwitchboardError(
            503, f"{chosen['id']} is on this node's list but nobody said where "
                 f"it answers: its entry needs an `endpoint:`")
    return chosen


def _post_json(url: str, payload: Dict[str, Any], *, key: str = "",
               timeout: int = DEFAULT_TIMEOUT,
               opener: Any = None) -> Dict[str, Any]:
    data = json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    request = urllib.request.Request(url, data=data, headers=headers,
                                     method="POST")
    with (opener or urllib.request.urlopen)(request, timeout=timeout) as answer:
        return json.loads(answer.read().decode("utf-8"))


def _messages(text: str, messages: Optional[List[Dict[str, str]]]) -> List[Dict[str, str]]:
    out = list(messages or ([{"role": "user", "content": text}] if text else []))
    if not out:
        raise SwitchboardError(400, "a question needs a `text` or some `messages`")
    size = sum(len(str(m.get("content") or "")) for m in out)
    if size > MESSAGE_MAX_CHARS:
        raise SwitchboardError(
            400, f"this is {size} characters and the node takes at most "
                 f"{MESSAGE_MAX_CHARS} in one go")
    for message in out:
        if str(message.get("role") or "") not in ("system", "user", "assistant"):
            raise SwitchboardError(
                400, "every message says who is speaking: system, user or assistant")
    return out


# ── l'avviso prima, che è un consenso ────────────────────────────────────────

def embargoed_by(document: Optional[Dict[str, Any]], *, today: str = "") -> List[str]:
    """Who deposited material in this room that is still under embargo.

    Read from the register the deposit door already writes: an attribution act
    carries `embargo` (a date) and the author. A date in the future means the
    material is not public yet, and the person who deposited it is the person
    whose work would leave with the sentence.
    """
    when = today or _today()
    names: List[str] = []
    for section in (document or {}).get("graphs", {}).values() \
            if isinstance((document or {}).get("graphs"), dict) else []:
        if not isinstance(section, dict):
            continue
        for node in section.get("nodes") or []:
            data = (node or {}).get("data") or {}
            until = str(data.get("embargo") or "").strip()
            if not until or until <= when:
                continue
            who = str(data.get("author_name") or data.get("author") or "").strip()
            if who and who not in names:
                names.append(who)
    return names


def caveat_for(chosen: Dict[str, Any], *,
               holders: Optional[List[str]] = None) -> Optional[Dict[str, Any]]:
    """What travels WITH the answer when the model is not sovereign and no
    gate was owed, or None.

    «Girare in locale non basta: un modello non validato è trattato come
    esterno» (E.D., 30 November 2026). Treated how, exactly, is the part worth
    getting right: an unvalidated local model is not a leak, it is a model
    nobody has checked, with a program nobody has checked running it. So it
    earns the other two thirds of signalling — it is said, and it is written
    into the DTC and the count — without the consent gate, which exists for
    data that leave. A gate on every sentence of a field notebook would teach
    people to click through gates, which is how a real warning stops working.

    WHERE THE WEIGHTS RUN CHANGES THE SENTENCE, not the treatment. A `partner`
    entry (PSNC, since 15 December 2026) is infrastructure of the project: it
    earns no gate, because the text stays inside the project — but it does
    leave this node, and saying «nothing left» of it would be false. A sentence
    about sovereignty that says the false thing is the most expensive defect
    this switchboard can carry, so `partner` has its own sentence; and with
    embargoed material in the room it names who deposited it, exactly as
    :func:`warning_for` does for a third party's service.
    """
    if chosen.get("runs_at") == "external" or chosen.get("sovereign"):
        return None
    why = chosen.get("denied") or ("nobody has validated it with the program "
                                   "that runs it")
    runs_at = str(chosen.get("runs_at") or "")
    standing = (f"and it is not a sovereign model of StratiGraph: {why}. "
                f"What it produced carries that in its DTC")
    said: Dict[str, Any] = {"sovereign": False, "model": chosen["id"],
                            "runs_at": runs_at}
    if runs_at == "partner":
        provider = chosen.get("provider") or "a partner"
        said["provider"] = provider
        said["embargo_holders"] = list(holders or [])
        sentence = (f"{chosen['id']} runs on {provider}'s platform, a partner "
                    f"of the project: your text left this node but stayed "
                    f"within the project's infrastructure — {standing}")
        if holders:
            sentence += (f". This room holds material still under embargo, "
                         f"deposited by {', '.join(holders)}")
    else:
        sentence = (f"{chosen['id']} runs on this side, so nothing left — "
                    f"{standing}")
    said["sentence"] = sentence
    return said


def warning_for(chosen: Dict[str, Any], *, room: str = "",
                holders: Optional[List[str]] = None) -> Optional[Dict[str, Any]]:
    """What a person must be told BEFORE a call leaves, or None.

    Only a third party's service earns the gate: that is where the data leave.
    A model that runs on this side but is not validated earns `caveat_for`
    instead — said and written down, not gated.
    """
    if chosen.get("runs_at") != "external":
        return None
    provider = chosen.get("provider") or "a third party"
    sentence = (f"{chosen['id']} is a third party's service ({provider}): what "
                f"you send leaves the ecosystem and is read by whoever runs it")
    if holders:
        sentence += (f". This room holds material still under embargo, deposited "
                     f"by {', '.join(holders)}")
    sentence += ". Repeat the question with `accept_external: true` to go on"
    return {"external": True, "model": chosen["id"], "provider": provider,
            "room": room, "embargo_holders": list(holders or []),
            "sentence": sentence}


def external_cap(environ: Optional[Dict[str, str]] = None) -> int:
    """How many external calls this node makes in a day. 0 is off, which is
    the default: counted always, limited only where there is real spending."""
    env = environ if environ is not None else os.environ
    try:
        return max(0, int((env.get("EM_EXTERNAL_DAILY_MAX") or "0").strip() or 0))
    except ValueError:
        return 0


# ── le ricevute: la provenienza che il nodo ha MISURATO ──────────────────────

class Receipts:
    """One record per call, kept with the count.

    The point is the deposit door: a file made by a model is deposited with
    the `call_ref` of the call that made it, and the node writes the
    provenance **from its own record** rather than from what the client says.
    A provenance a client could write freely is a provenance nobody can
    check.
    """

    def __init__(self, store: UsageStore) -> None:
        self.store = store
        self._lock = threading.Lock()

    @staticmethod
    def _day_of(ref: str) -> str:
        return ref.split(":", 1)[0] if ":" in ref else ""

    def put(self, record: Dict[str, Any]) -> str:
        day = record.get("day") or _today()
        ref = f"{day}:{uuid.uuid4().hex[:16]}"
        with self._lock:
            kept = self.store.get(f"{day}.calls") or {}
            kept[ref] = dict(record, ref=ref)
            self.store.put(f"{day}.calls", kept)
        return ref

    def get(self, ref: str) -> Optional[Dict[str, Any]]:
        day = self._day_of(str(ref or ""))
        if not day:
            return None
        kept = self.store.get(f"{day}.calls") or {}
        found = kept.get(ref)
        return dict(found) if isinstance(found, dict) else None


class Switchboard:
    """The node's one way to ask a model something."""

    def __init__(self, ledger: Ledger, receipts: Optional[Receipts] = None,
                 jobs: Optional[Jobs] = None) -> None:
        self.ledger = ledger
        self.receipts = receipts or Receipts(ledger.store)
        self.jobs = jobs or Jobs(ledger.store)

    def ask(self, role: str, *, person: str, text: str = "",
            messages: Optional[List[Dict[str, str]]] = None, room: str = "",
            wanted: str = "", temperature: Optional[float] = None,
            accept_external: bool = False, job: str = "",
            embargo_holders: Optional[List[str]] = None,
            environ: Optional[Dict[str, str]] = None,
            opener: Any = None) -> Dict[str, Any]:
        """Ask the model that covers a role, and count the call.

        Returns `{answer, answered_by, call_ref, seconds, tokens}`. Raises
        :class:`SwitchboardError` with the sentence — and, before a call that
        would leave the ecosystem, with the warning the person must see.
        """
        env = environ if environ is not None else os.environ
        chosen = choose(role, wanted, env)
        # IL RECINTO DEL LAVORO, prima di scegliere se uscire: un giro che ha
        # finito quello che aveva si ferma qui, e il rifiuto dice quanto era il
        # tetto e quanto si è speso.
        if job:
            self.jobs.room_left(job, person)
        warning = warning_for(chosen, room=room, holders=embargo_holders)
        if warning and not accept_external:
            # NOT A REFUSAL: a yes is one field away. It is the only way the
            # node can be sure the person knew (E.D., 30 Nov 2026).
            raise SwitchboardError(409, warning["sentence"], warning)
        if warning:
            cap = external_cap(env)
            if cap:
                made = sum(row["calls"] for row in self.ledger.rows()
                           if not row["sovereign"]
                           and row["model"] == chosen["id"])
                if made >= cap:
                    self.ledger.note(person=person, room=room, model=chosen["id"],
                                     role=role, sovereign=False, seconds=0.0,
                                     failed=True)
                    raise SwitchboardError(
                        429, f"this node has already made {made} calls today to "
                             f"{chosen['id']}, which is its daily ceiling "
                             f"({cap}). It starts again tomorrow, or its manager "
                             f"raises EM_EXTERNAL_DAILY_MAX", warning)
        body = _messages(text, messages)
        payload: Dict[str, Any] = {"model": chosen["id"], "messages": body,
                                   "stream": False}
        if temperature is not None:
            payload["temperature"] = float(temperature)
        url = chosen["endpoint"].rstrip("/") + "/chat/completions"
        timeout = int((env.get("EM_MODEL_TIMEOUT") or DEFAULT_TIMEOUT))
        started = time.monotonic()
        try:
            told = _post_json(url, payload, key=key_for(chosen.get("provider", ""), env),
                              timeout=timeout, opener=opener)
        except Exception as exc:  # noqa: BLE001 — every failure is counted
            seconds = time.monotonic() - started
            self.ledger.note(person=person, room=room, model=chosen["id"],
                             role=role, sovereign=bool(chosen["sovereign"]),
                             seconds=seconds, failed=True)
            # THE KEY IS NEVER IN THE SENTENCE: only the kind of failure and
            # the model's name, which the caller may see anyway.
            raise SwitchboardError(
                502, f"{chosen['id']} did not answer "
                     f"({type(exc).__name__} after {seconds:.1f}s)") from None
        seconds = time.monotonic() - started
        answer = ""
        try:
            answer = str(told["choices"][0]["message"]["content"])
        except (KeyError, IndexError, TypeError):
            self.ledger.note(person=person, room=room, model=chosen["id"],
                             role=role, sovereign=bool(chosen["sovereign"]),
                             seconds=seconds, failed=True)
            raise SwitchboardError(
                502, f"{chosen['id']} answered something this node cannot "
                     f"read: an OpenAI-compatible reply carries "
                     f"choices[0].message.content") from None
        usage = told.get("usage") or {}
        counted = self.ledger.note(
            person=person, room=room, model=chosen["id"], role=role,
            sovereign=bool(chosen["sovereign"]), seconds=seconds,
            tokens_in=usage.get("prompt_tokens") or 0,
            tokens_out=usage.get("completion_tokens") or 0)
        spent = None
        if job:
            spent = self.jobs.spend(
                job, calls=1,
                tokens=int(usage.get("prompt_tokens") or 0)
                + int(usage.get("completion_tokens") or 0))
        # THE RECEIPT, so that a file made from this answer can be deposited
        # with a provenance the node measured rather than one the client wrote.
        call_ref = self.receipts.put({
            "model": chosen["id"], "runs_at": chosen["runs_at"],
            "sovereign": bool(chosen["sovereign"]),
            "provider": chosen.get("provider", ""), "role": role,
            "person": person, "room": room,
            "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "tokens_in": int(usage.get("prompt_tokens") or 0),
            "tokens_out": int(usage.get("completion_tokens") or 0),
            "seconds": round(seconds, 3)})
        return {
            "caveat": caveat_for(chosen, holders=embargo_holders),
            "answer": answer,
            "answered_by": {"id": chosen["id"], "runs_at": chosen["runs_at"],
                            "sovereign": bool(chosen["sovereign"]),
                            "provider": chosen.get("provider", "")},
            "role": role,
            "call_ref": call_ref,
            "seconds": round(seconds, 3),
            "tokens": {"in": int(usage.get("prompt_tokens") or 0),
                       "out": int(usage.get("completion_tokens") or 0)},
            "counted": counted,
            "job": spent,
        }


#: the node's one ledger and one switchboard, like the other stores
USAGE_STORE = usage_store_from_env()
LEDGER = Ledger(USAGE_STORE)
RECEIPTS = Receipts(USAGE_STORE)
JOBS = Jobs(USAGE_STORE)
SWITCHBOARD = Switchboard(LEDGER, RECEIPTS, JOBS)
