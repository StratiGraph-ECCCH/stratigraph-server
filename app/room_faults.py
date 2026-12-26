"""A room that does not read makes itself heard (MICRO-DTC6, E.D. 25 Dec 2026).

**The gate does not change.** A room whose document will not read is still a
room that might hold an embargo nobody can see, so every file the node cannot
clear stays unserved (`main._rights_seen_anywhere`, fail-closed). What changes
is that the person who looks after the node learns it AT ONCE, with the name of
the room to repair — instead of learning it from somebody who could not open a
picture.

One record per FAULT, not per file:

* the first failed read of a room OPENS a fault: one line in the log at level
  ERROR, an entry here with the room, its title when the register knows it,
  since when, the error in one sentence, the last revision that still reads
  (when the store keeps a history: `documents` is append-only) and what to do;
* the next failures of the same room only count (`failures`), and log nothing;
* the first read that succeeds again CLOSES it: one line in the log, and the
  fault moves to `history`, where it stays (bounded: the last `HISTORY` ones).

Who sees what: `/v1/health` is public and says only `degraded` and how many
(`count`) — never a name. The names, titles and errors are for
`/v1/admin/health`, behind the operator capability.

**No channel to the operators is invented here.** This node has none today (no
mail, no webhook): the log line and the admin page are where an operator looks.
If a channel is ever added, `_opened` is the one place to call it.
"""

from __future__ import annotations

import json
import logging
import threading
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

log = logging.getLogger("stratigraph.rooms")

#: how many closed faults stay in the history
HISTORY = 50
#: how many older revisions are tried, newest first, to find one that reads
REVISIONS_TRIED = 20


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def one_sentence(exc: BaseException) -> str:
    """The error in one sentence: its kind and its first line, never a trace."""
    text = " ".join(str(exc).split()).strip("'\"")
    if len(text) > 200:
        text = text[:197] + "…"
    kind = type(exc).__name__
    return f"{kind}: {text}" if text else kind


def last_readable_revision(store: Any, room_id: str,
                           readable: Optional[Callable[[Dict[str, Any]], Any]] = None
                           ) -> Optional[int]:
    """The newest revision BEFORE the current one whose bytes read — or None.

    Only a store that keeps a history can answer (`revisions` and `raw_at`: the
    Postgres `documents`, append-only). The current revision is skipped: it is
    the one that does not read. `readable`, when given, is the same reader the
    gate applies to a document (it raises when the document will not do)."""
    revisions = getattr(store, "revisions", None)
    raw_at = getattr(store, "raw_at", None)
    if not callable(revisions) or not callable(raw_at):
        return None
    try:
        numbers = sorted((int(r["revision"]) for r in revisions(room_id)), reverse=True)
    except Exception:  # noqa: BLE001 — the history will not list: nothing to offer
        return None
    for number in numbers[1:REVISIONS_TRIED + 1]:
        try:
            found = raw_at(room_id, number)
            if found is None:
                continue
            document = json.loads(bytes(found[0]).decode("utf-8"))
            if readable is not None:
                readable(document)
            return number
        except Exception:  # noqa: BLE001 — this one does not read either: older
            continue
    return None


class RoomFaults:
    """The faults of the rooms of ONE registry (`RoomRegistry.faults`)."""

    def __init__(self, store: Any = None,
                 title_of: Optional[Callable[[str], str]] = None,
                 readable: Optional[Callable[[Dict[str, Any]], Any]] = None) -> None:
        self.store = store
        self._title_of = title_of
        #: the reader a restored revision must pass (set by `main`: the gate's)
        self.readable = readable
        self._open: Dict[str, Dict[str, Any]] = {}
        self._history: List[Dict[str, Any]] = []
        self._lock = threading.Lock()

    # ── what the readers call ────────────────────────────────────────────────

    def failed(self, room_id: str, exc: BaseException, *, origin: str = "store",
               extra: Optional[Dict[str, Any]] = None) -> None:
        """A read of this room failed. Opens the fault the first time, counts
        the next ones. Never raises: it is an echo of the failure, not a
        condition of the answer.

        MICRO-DTC8 · between `rights` and the other origins, the new one
        replaces the open fault (it goes to the history, `replaced_by`): a
        document whose rights do not read is a document that reads, so a
        `document` or `store` fault open before it is over — and the reverse.
        `store` and `document` still count on one fault, as in DTC6. `extra` is kept on the fault
        (the findings and the files kept closed, for `rights`)."""
        try:
            with self._lock:
                fault = self._open.get(room_id)
                if fault is not None and (fault["origin"] == origin or "rights" not in
                                          (fault["origin"], origin)):
                    fault["failures"] += 1
                    fault["last_failure"] = _now()
                    if extra:
                        fault.update({k: v for k, v in extra.items()
                                      if k not in ("held",) or v})
                    return
                if fault is not None:
                    del self._open[room_id]
                    self._history.append({**fault, "closed": _now(),
                                          "replaced_by": origin})
                    del self._history[:-HISTORY]
                fault = {"room": room_id, "title": "", "since": _now(),
                         "last_failure": None, "failures": 1,
                         "error": one_sentence(exc), "origin": origin,
                         "last_readable_revision": None, "what_to_do": "",
                         **(extra or {})}
                self._open[room_id] = fault
            self._describe(fault)
            self._point_to_the_repair(fault)
            self._opened(fault)
        except Exception:  # noqa: BLE001 — never louder than the fault itself
            log.exception("room %r: could not record its fault", room_id)

    def read(self, room_id: str, *, origin: Optional[str] = None) -> None:
        """A read of this room succeeded. Closes its fault, if one is open —
        and, when `origin` is given, only a fault of that origin (a store read
        that works says nothing about a document the gate could not read).

        MICRO-DTC8 · a fault of origin `rights` is closed only by a read that
        says so (`origin="rights"`: the finder found nothing): that the
        document reads is exactly what such a fault is about."""
        if room_id not in self._open:             # the common case, no lock
            return
        with self._lock:
            fault = self._open.get(room_id)
            if fault is None or (origin is not None and fault["origin"] != origin):
                return
            if fault["origin"] == "rights" and origin != "rights":
                return
            del self._open[room_id]
            closed = {**fault, "closed": _now()}
            self._history.append(closed)
            del self._history[:-HISTORY]
        log.warning("room %r reads again (it did not since %s, %d failed reads): "
                    "the fault is closed", room_id, fault["since"], fault["failures"])

    # ── what the pages ask ───────────────────────────────────────────────────

    def count(self) -> int:
        return len(self._open)

    def is_open(self, room_id: str) -> bool:
        return room_id in self._open

    def open_faults(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [dict(f) for f in sorted(self._open.values(), key=lambda f: f["since"])]

    def history(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [dict(f) for f in reversed(self._history)]

    # ── inside ───────────────────────────────────────────────────────────────

    def _describe(self, fault: Dict[str, Any]) -> None:
        room_id = fault["room"]
        if fault["origin"] == "rights":
            self._describe_rights(fault)
            return
        if self._title_of is not None:
            try:
                title = str(self._title_of(room_id) or "")
                fault["title"] = "" if title == room_id else title
            except Exception:  # noqa: BLE001 — a title is a courtesy
                pass
        history = getattr(self.store, "revisions", None)
        if callable(history):
            try:
                history(room_id)
            except Exception:  # noqa: BLE001 — the store itself does not answer
                fault["what_to_do"] = (
                    "The document store itself does not answer: check that it is "
                    "reachable (the database, its credentials). Nothing is to be "
                    "restored until it answers.")
                return
        revision = last_readable_revision(self.store, room_id, self.readable)
        fault["last_readable_revision"] = revision
        if revision is not None:
            fault["what_to_do"] = (
                f"Revision {revision} still reads: restore it from the operator's "
                f"page (POST /v1/admin/rooms/{room_id}/restore-revision). It is "
                f"written as a NEW revision; nothing is deleted.")
        elif callable(getattr(self.store, "revisions", None)):
            fault["what_to_do"] = (
                "No earlier revision of this room reads: restore its document from "
                "a backup of the documents database, then ask for a file again.")
        else:
            fault["what_to_do"] = (
                "This store keeps no history of the room: repair or replace its "
                "document file from a backup (or check that the store is "
                "reachable), then ask for a file again.")

    def _describe_rights(self, fault: Dict[str, Any]) -> None:
        """MICRO-DTC8 · the document reads, but pieces that say who may read a
        file do not: which files are kept closed, and how they open again."""
        room_id = fault["room"]
        if self._title_of is not None:
            try:
                title = str(self._title_of(room_id) or "")
                fault["title"] = "" if title == room_id else title
            except Exception:  # noqa: BLE001
                pass
        held = fault.get("held")
        closed = (f"{held} file(s) of it are kept closed" if held
                  else "its files were kept closed when this damage was first met")
        fault["what_to_do"] = (
            f"The room reads, but pieces that say who may read its files do not "
            f"(an embargo, a licence, the link to a file): {closed} until a person "
            f"decides. Put the rights right in the room (EMStudio, or a repair), "
            f"then open the files again: POST /v1/rooms/{room_id}/repair/release "
            f"(the operator's page, Node Health, lists them). The fault closes by "
            f"itself at the first read that finds nothing missing.")

    def _point_to_the_repair(self, fault: Dict[str, Any]) -> None:
        """MICRO-RIP2: the warning leads to the diagnosis and the repair, when
        this node's s3Dgraphy has the repairer."""
        try:
            from .room_repair import repairer
            if repairer() is None:
                return
        except Exception:  # noqa: BLE001
            return
        fault["what_to_do"] = (fault["what_to_do"] + " " if fault["what_to_do"] else "") + (
            f"Or diagnose and repair it: GET /v1/rooms/{fault['room']}/repair "
            f"(the operator's page, Node Health, proposes it).")

    def _opened(self, fault: Dict[str, Any]) -> None:
        """The one place a new fault is announced. Today: the log, at ERROR."""
        # MICRO-DTC8 · the register of problems keeps it, one entry per room
        # and origin (`app/problems.py`: these `extra` say how)
        extra = {"problem_kind": "room_fault",
                 "problem_key": f"{fault['room']}|{fault['origin']}",
                 "problem_detail": {"room": fault["room"], "origin": fault["origin"]}}
        if fault["origin"] == "rights":
            log.error("room %r%s: pieces that carry rights do not read since %s "
                      "— %s. %s", fault["room"],
                      f" («{fault['title']}»)" if fault["title"] else "",
                      fault["since"], fault["error"], fault["what_to_do"], extra=extra)
            return
        log.error("room %r%s does not read since %s — %s. Files the node cannot "
                  "clear without it are not served until it does. %s",
                  fault["room"], f" («{fault['title']}»)" if fault["title"] else "",
                  fault["since"], fault["error"], fault["what_to_do"], extra=extra)
