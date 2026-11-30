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
    the door should answer with, so the refusal is written once, here."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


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
        with self._lock:
            return sorted(self._data)


class DirectoryUsageStore:
    """A directory of `<day>.usage.json`, written atomically. One file per day
    so that a year of counting is a year of small files, and a day can be read
    without reading the rest."""

    def __init__(self, root: str) -> None:
        self.root = pathlib.Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, day: str) -> pathlib.Path:
        safe = "".join(c if c.isalnum() or c in "-" else "_" for c in day)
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
        return sorted(p.name[: -len(".usage.json")]
                      for p in self.root.glob("*.usage.json"))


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
    local = [c for c in candidates if c["runs_at"] != "external"]
    if not local:
        names = ", ".join(c["id"] for c in candidates)
        raise SwitchboardError(
            503, f"the only model this node has for {role!r} is a third "
                 f"party's service ({names}), and calling one takes the "
                 f"warning before the call, the provenance in the DTC and the "
                 f"count of what it spends — which are not built yet. Add a "
                 f"model that runs on the node's own side, or wait for them")
    chosen = local[0]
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


class Switchboard:
    """The node's one way to ask a model something."""

    def __init__(self, ledger: Ledger) -> None:
        self.ledger = ledger

    def ask(self, role: str, *, person: str, text: str = "",
            messages: Optional[List[Dict[str, str]]] = None, room: str = "",
            wanted: str = "", temperature: Optional[float] = None,
            environ: Optional[Dict[str, str]] = None,
            opener: Any = None) -> Dict[str, Any]:
        """Ask the model that covers a role, and count the call.

        Returns `{answer, answered_by: {id, runs_at, sovereign}, seconds,
        tokens}`. Raises :class:`SwitchboardError` with the sentence.
        """
        env = environ if environ is not None else os.environ
        chosen = choose(role, wanted, env)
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
        return {
            "answer": answer,
            "answered_by": {"id": chosen["id"], "runs_at": chosen["runs_at"],
                            "sovereign": bool(chosen["sovereign"]),
                            "provider": chosen.get("provider", "")},
            "role": role,
            "seconds": round(seconds, 3),
            "tokens": {"in": int(usage.get("prompt_tokens") or 0),
                       "out": int(usage.get("completion_tokens") or 0)},
            "counted": counted,
        }


#: the node's one ledger and one switchboard, like the other stores
USAGE_STORE = usage_store_from_env()
LEDGER = Ledger(USAGE_STORE)
SWITCHBOARD = Switchboard(LEDGER)
