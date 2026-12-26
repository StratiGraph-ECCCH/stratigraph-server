"""THE ROOMS THAT ARE ALREADY BROKEN ARE FOUND AT START-UP (MICRO-DTC7, point 1;
E.D. 25 Dec 2026, «ok a tutto», on the first question of DTC6).

DTC6 opens a fault at the FIRST FAILED READ: a room already broken when the node
starts was learnt when somebody first asked for a file. This round reads, as
soon as the node is up, the document of every room with the SAME READ the gate
makes (`rooms._gate_reads`, the digest index's walk) and opens the faults of
DTC6 — the same record, the same ERROR line, the same page.

What it promises, and how:

* **it does not delay the start, nor `/v1/health`**: it is a task started by the
  lifespan after a short wait, and every read runs in a worker thread
  (`asyncio.to_thread`): the event loop only counts;
* **it opens no working copy**: it asks the store for the document (`store.get`
  on the room's container references, in the order `RoomRegistry.get` uses)
  and drops it. No `Room`, no journal, no index entry, nothing kept;
* **it goes slowly**: one room at a time, a pause between two
  (`EM_ROOM_SWEEP_PAUSE`, seconds, default 0.2), and a MEMORY LIMIT: a document
  larger than `EM_ROOM_SWEEP_MAX_MB` (default 64 MB on disk) is not read by the
  round — it is counted as `skipped`, and the gate reads it at the first
  request, as before. Measured on 25 Dec 2026 (copies of Basilica and Great
  Temple, `tracemalloc`): reading and walking a document costs 3.3–4.4 times
  its bytes, plus the bytes themselves; so the limit keeps the round under
  ~350 MB at worst, one document at a time;
* **it can be switched off**: `EM_ROOM_SWEEP=0`;
* **`/v1/health` says where it is**: `room_reads.sweep` — `off`, `waiting`,
  `running` or `done`, with how many rooms, read, unreadable, skipped. Never a
  name: the names are on `/v1/admin/health`, as in DTC6.

**It closes nothing it did not see.** A room that reads closes its fault only
when nobody holds a working copy of it: when a copy is live, the gate reads the
copy, not the stored document, and the round has no say about it. A room
somebody opened meanwhile is skipped (`live`).
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

log = logging.getLogger("stratigraph.rooms")

ENV_SWITCH = "EM_ROOM_SWEEP"
ENV_PAUSE = "EM_ROOM_SWEEP_PAUSE"
ENV_MAX_MB = "EM_ROOM_SWEEP_MAX_MB"
ENV_DELAY = "EM_ROOM_SWEEP_DELAY"

DEFAULT_PAUSE = 0.2
DEFAULT_MAX_MB = 64.0
DEFAULT_DELAY = 2.0


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _float_env(name: str, default: float) -> float:
    try:
        value = float(os.environ.get(name, "") or default)
        return value if value >= 0 else default
    except ValueError:
        return default


def enabled() -> bool:
    return os.environ.get(ENV_SWITCH, "1").strip() != "0"


class RoomSweep:
    """Where the round is, for `/v1/health`: numbers, never names."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._state: Dict[str, Any] = {"state": "off" if not enabled() else "waiting",
                                       "rooms": 0, "read": 0, "unreadable": 0,
                                       "rights": 0, "skipped": 0, "live": 0,
                                       "started": None, "finished": None}

    def said(self) -> Dict[str, Any]:
        with self._lock:
            return dict(self._state)

    def _set(self, **values: Any) -> None:
        with self._lock:
            self._state.update(values)

    def _add(self, key: str) -> None:
        with self._lock:
            self._state[key] += 1


#: the round of this process
SWEEP = RoomSweep()


def _size(store: Any, ref: str) -> Optional[int]:
    """How many bytes the stored document has, when the store can say it
    without reading it — else None (then the round reads it)."""
    path_of = getattr(store, "_path", None)
    if callable(path_of):
        try:
            path = path_of(ref)
            return path.stat().st_size if path.is_file() else None
        except Exception:  # noqa: BLE001
            return None
    revisions = getattr(store, "revisions", None)
    if callable(revisions):
        try:
            rows = revisions(ref)
            return int(rows[-1]["bytes"]) if rows else None
        except Exception:  # noqa: BLE001 — the read itself will say it
            return None
    return None


def room_ids(registry: Any) -> List[str]:
    """Every room the gate could ask: the declared ones and the containers of
    the store (a room that predates the register), as `_rooms_holding` does."""
    ids = set()
    try:
        ids.update(registry.rooms_store.ids())
    except Exception as exc:  # noqa: BLE001
        log.warning("room sweep: the register of the rooms does not list: %s", exc)
    listing = getattr(registry.store, "rooms", None)
    if callable(listing):
        try:
            ids.update(listing())
        except Exception as exc:  # noqa: BLE001
            log.warning("room sweep: the document store does not list: %s", exc)
    return sorted(ids)


def sweep_one(registry: Any, room_id: str, *, max_bytes: Optional[int] = None) -> str:
    """Read ONE room as the gate would, without opening it. → what happened:
    `read`, `unreadable`, `skipped` (too big, or in the bin, or no document),
    `live` (a working copy is open: the gate reads that), `rights` (it reads,
    but pieces that carry rights do not: MICRO-DTC8)."""
    from .rooms import _gate_reads
    if registry.peek(room_id) is not None:
        return "live"
    try:
        descriptor = registry.descriptor(room_id)
    except Exception as exc:  # noqa: BLE001 — the register: a store read
        registry.faults.failed(room_id, exc, origin="store")
        return "unreadable"
    if descriptor.trashed_at:
        return "skipped"
    store = registry.store
    document = None
    try:
        for ref in descriptor.container_refs or [room_id]:
            if max_bytes is not None:
                size = _size(store, ref)
                if size is not None and size > max_bytes:
                    log.info("room sweep: %r is %d bytes, over the round's limit "
                             "(%s): the gate reads it at the first request",
                             room_id, size, ENV_MAX_MB)
                    return "skipped"
            document = store.get(ref)
            if document is not None:
                break
    except Exception as exc:  # noqa: BLE001 — the store does not read it
        registry.faults.failed(room_id, exc, origin="store")
        return "unreadable"
    if document is None:
        return "skipped"                  # nothing written: nothing to hide
    try:
        _gate_reads(document)
    except Exception as exc:  # noqa: BLE001 — the gate would refuse: a fault
        registry.faults.failed(room_id, exc, origin="document")
        del document
        return "unreadable"
    # it reads. A fault opened earlier closes — unless a copy went live meanwhile
    if registry.peek(room_id) is None:
        registry.faults.read(room_id)
        # MICRO-DTC8 · and what the gate's walk passes over: the pieces that
        # carry rights and do not read open a fault of origin `rights`, and
        # keep the files closed (the study's own embargo asked of the library
        # here: the round has the time the gate has not)
        from . import rights_damage
        if rights_damage.observed(room_id, document, faults=registry.faults) is not None:
            del document
            return "rights"
    del document
    return "read"


async def run(registry: Any, sweep: Optional[RoomSweep] = None, *,
              pause: Optional[float] = None, max_mb: Optional[float] = None,
              delay: Optional[float] = None) -> Dict[str, Any]:
    """The round: every room once, one at a time, off the event loop."""
    sweep = sweep if sweep is not None else SWEEP
    pause = _float_env(ENV_PAUSE, DEFAULT_PAUSE) if pause is None else pause
    max_mb = _float_env(ENV_MAX_MB, DEFAULT_MAX_MB) if max_mb is None else max_mb
    delay = _float_env(ENV_DELAY, DEFAULT_DELAY) if delay is None else delay
    max_bytes = int(max_mb * 1024 * 1024) if max_mb > 0 else None
    sweep._set(state="waiting")
    if delay:
        await asyncio.sleep(delay)
    ids = await asyncio.to_thread(room_ids, registry)
    sweep._set(state="running", rooms=len(ids), read=0, unreadable=0, rights=0,
               skipped=0, live=0, started=_now(), finished=None)
    for number, room_id in enumerate(ids):
        try:
            outcome = await asyncio.to_thread(sweep_one, registry, room_id,
                                              max_bytes=max_bytes)
        except Exception as exc:  # noqa: BLE001 — the round never stops the node
            log.warning("room sweep: %r could not be read by the round: %s", room_id, exc)
            outcome = "skipped"
        sweep._add(outcome)
        if pause and number + 1 < len(ids):
            await asyncio.sleep(pause)
    sweep._set(state="done", finished=_now())
    said = sweep.said()
    log.info("room sweep: %d rooms, %d read, %d unreadable, %d with rights that "
             "do not read, %d skipped, %d live", said["rooms"], said["read"],
             said["unreadable"], said["rights"], said["skipped"], said["live"])
    return said
