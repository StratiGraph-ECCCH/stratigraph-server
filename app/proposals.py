"""PROPOSALS: what an assistant would write, waiting for a person to say yes.

Decided by E.D. on 30 November 2026. An intelligence that writes into the graph
of a live excavation is useful and dangerous at once, so by default a write
that arrives through the MCP surface is born as a **proposal** that somebody in
the room confirms with one gesture. Direct writing is turned on **per room**,
by whoever manages it. It is the same principle as the number the node
proposes: the machine says it, whoever is digging confirms it.

**A proposal is not a write**, and this file is where that sentence is made
true: proposals live in a little store BESIDE the room — the same shape as the
reservations of numbers (`app/numbers.py`) — and never in the graph. The two
ways into the graph stay two (`tests/test_write_paths.py`), and a proposal
nobody confirms leaves nothing behind but its own expiry.
"""

from __future__ import annotations

import json
import os
import pathlib
import threading
import time
import uuid
from typing import Any, Dict, List, Optional, Protocol

#: A proposal nobody looks at is a proposal nobody wanted: seven days, and the
#: room is clean again. Long enough for a weekend and a Monday.
TTL_SECONDS = 7 * 24 * 60 * 60

#: The most proposals one room keeps at once, so a client in a loop cannot
#: turn the room's folder into a mailbox.
MAX_PER_ROOM = 200


class ProposalError(ValueError):
    """Something the caller can fix, with the sentence that says what."""


#: THE GESTURES A CONFIRMATION MAY DECLARE (E.D., 13 December 2026). A delicate
#: proposal — changing a written value, removing a relation, deleting a unit or
#: an attachment — is confirmed only with one of the EXPLICIT ones: the voice
#: that made the proposal must not be the voice that confirms its removal.
GESTURES = ("touch", "click", "keyboard", "voice")
EXPLICIT_GESTURES = ("touch", "click", "keyboard")
RISKS = ("normal", "delicate")


def confirmation_refused(item: Dict[str, Any], gesture: str) -> str:
    """Why this confirmation cannot be taken, or ``""``. Checked BEFORE the
    proposal is taken out of the list, so a refusal leaves it confirmable."""
    gesture = str(gesture or "").strip().lower()
    if gesture and gesture not in GESTURES:
        return (f"a gesture is one of {', '.join(GESTURES)} (not {gesture!r})")
    if item.get("risk") == "delicate" and gesture not in EXPLICIT_GESTURES:
        return ("this proposal is DELICATE — it changes or removes what is already "
                "written — and is confirmed only with an explicit gesture: declare "
                "`gesture` as touch, click or keyboard. The voice does not confirm "
                "a removal")
    return ""


# ── lo store, come quello delle prenotazioni ─────────────────────────────────

class ProposalStore(Protocol):
    def get(self, room_id: str) -> Optional[Dict[str, Any]]: ...

    def put(self, room_id: str, record: Dict[str, Any]) -> None: ...

    def ids(self) -> List[str]: ...


class InMemoryProposalStore:
    """Trials and portable. Dies with the process."""

    def __init__(self) -> None:
        self._data: Dict[str, str] = {}
        self._lock = threading.Lock()

    def get(self, room_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            raw = self._data.get(room_id)
        return json.loads(raw) if raw is not None else None

    def put(self, room_id: str, record: Dict[str, Any]) -> None:
        blob = json.dumps(record, sort_keys=True, ensure_ascii=False)
        with self._lock:
            self._data[room_id] = blob

    def ids(self) -> List[str]:
        with self._lock:
            return sorted(self._data)


class DirectoryProposalStore:
    """A directory of `<room>.proposals.json`, written atomically, beside the
    access lists: a proposal somebody is waiting to confirm must survive a
    restart, or the restart is a silent refusal."""

    def __init__(self, root: str) -> None:
        self.root = pathlib.Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, room_id: str) -> pathlib.Path:
        safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in room_id)
        return self.root / f"{safe}.proposals.json"

    def get(self, room_id: str) -> Optional[Dict[str, Any]]:
        path = self._path(room_id)
        if not path.is_file():
            return None
        return json.loads(path.read_text(encoding="utf-8"))

    def put(self, room_id: str, record: Dict[str, Any]) -> None:
        path = self._path(room_id)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(record, ensure_ascii=False, indent=1,
                                  sort_keys=True), encoding="utf-8")
        tmp.replace(path)

    def ids(self) -> List[str]:
        return sorted(p.name[: -len(".proposals.json")]
                      for p in self.root.glob("*.proposals.json"))


def proposal_store_from_env(environ: Optional[Dict[str, str]] = None) -> ProposalStore:
    env = environ if environ is not None else os.environ
    directory = (env.get("EM_PROPOSALS_DIR") or env.get("EM_ACL_DIR")
                 or env.get("EM_SNAPSHOT_DIR"))
    if directory:
        return DirectoryProposalStore(directory)
    return InMemoryProposalStore()


def describe(store: ProposalStore) -> str:
    return {
        "InMemoryProposalStore": "memory (not durable — proposals die with the process)",
        "DirectoryProposalStore": "directory (beside the ACLs)",
    }.get(type(store).__name__, type(store).__name__)


class Proposals:
    """The room's waiting list, and the switch that makes it unnecessary."""

    def __init__(self, store: ProposalStore) -> None:
        self.store = store
        self._lock = threading.Lock()

    # ── la stanza ────────────────────────────────────────────────────────────

    def _read(self, room_id: str) -> Dict[str, Any]:
        record = self.store.get(room_id) or {}
        if not isinstance(record, dict):
            record = {}
        record.setdefault("direct", False)
        record.setdefault("items", {})
        return record

    def writes_directly(self, room_id: str) -> bool:
        """Whether this room lets an assistant write without a confirmation."""
        return bool(self._read(room_id).get("direct"))

    def set_direct(self, room_id: str, direct: bool) -> bool:
        with self._lock:
            record = self._read(room_id)
            record["direct"] = bool(direct)
            self.store.put(room_id, record)
            return record["direct"]

    # ── le proposte ──────────────────────────────────────────────────────────

    def _alive(self, record: Dict[str, Any], now: float) -> Dict[str, Any]:
        items = {pid: item for pid, item in (record.get("items") or {}).items()
                 if float(item.get("expires") or 0) > now}
        return items

    def waiting(self, room_id: str) -> List[Dict[str, Any]]:
        """The proposals still waiting, oldest first. Expired ones disappear
        at the reading: a proposal that timed out is not a refusal nobody
        wrote, it is a proposal nobody confirmed."""
        now = time.time()
        with self._lock:
            record = self._read(room_id)
            items = self._alive(record, now)
            if len(items) != len(record.get("items") or {}):
                record["items"] = items
                self.store.put(room_id, record)
        return sorted(items.values(), key=lambda i: i.get("since") or 0)

    def add(self, room_id: str, *, ops: List[Dict[str, Any]], person: str,
            model: str = "", note: str = "",
            graph_id: str = "", risk: str = "normal", tool: str = "",
            readback: Optional[Dict[str, str]] = None,
            source: Optional[Dict[str, Any]] = None,
            why: Optional[List[str]] = None) -> Dict[str, Any]:
        if not ops:
            raise ProposalError("a proposal with no operations proposes nothing")
        now = time.time()
        with self._lock:
            record = self._read(room_id)
            items = self._alive(record, now)
            if len(items) >= MAX_PER_ROOM:
                raise ProposalError(
                    f"this room is already holding {len(items)} proposals, "
                    f"which is as many as it keeps ({MAX_PER_ROOM}): confirm "
                    f"or discard some before adding more")
            pid = uuid.uuid4().hex[:16]
            item = {"id": pid, "room": room_id, "ops": list(ops),
                    "person": person, "model": model, "note": note,
                    "graph_id": graph_id, "since": now,
                    "expires": now + TTL_SECONDS,
                    # 13 Dec 2026: what the person reads back before saying
                    # yes, how delicate it is, which tool made it and from
                    # which recording — all of it on the proposal itself
                    "risk": risk if risk in RISKS else "delicate",
                    "tool": tool, "readback": dict(readback or {}),
                    "source": dict(source or {}), "why": list(why or [])}
            items[pid] = item
            record["items"] = items
            self.store.put(room_id, record)
            return dict(item)

    def peek(self, room_id: str, pid: str) -> Dict[str, Any]:
        """A waiting proposal, left where it is — to check a confirmation
        before taking it."""
        for item in self.waiting(room_id):
            if item.get("id") == str(pid):
                return dict(item)
        raise ProposalError(
            f"{pid!r} is not a proposal waiting in this room: it was "
            f"confirmed, discarded, or it expired")

    def take(self, room_id: str, pid: str) -> Dict[str, Any]:
        """Hand a proposal over and remove it: a proposal is confirmed once.

        Removing it BEFORE it is applied is deliberate — a confirmation that
        failed halfway must not stay in the list looking confirmable, because
        the half that landed would land twice.
        """
        now = time.time()
        with self._lock:
            record = self._read(room_id)
            items = self._alive(record, now)
            item = items.pop(str(pid), None)
            record["items"] = items
            self.store.put(room_id, record)
        if not item:
            raise ProposalError(
                f"{pid!r} is not a proposal waiting in this room: it was "
                f"confirmed, discarded, or it expired")
        return item

    def drop(self, room_id: str, pid: str) -> Dict[str, Any]:
        return self.take(room_id, pid)


PROPOSAL_STORE = proposal_store_from_env()
PROPOSALS = Proposals(PROPOSAL_STORE)
