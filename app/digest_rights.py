"""`digest_rights`: the photograph of what the digest index read in the graph.

MICRO-DTC3 (E.D., 25 December 2026, decision 2 of the first study). The digest
index (`digest_index.py`) keeps, per room, `{digest: rights}` — what
s3Dgraphy's `asset_rights` said about every file the room's graph names — and
rebuilds it when the room's revision moves. It lives in memory: a restart
forgets it, and nobody can ask it a question from outside the process.

This module writes the same thing down, **as a photograph**:

* one row per `(room, digest)`, with the room's revision (and the working copy
  it belongs to) it was read from, **rewritten whole** when the index rebuilds
  that room — the same invalidation, by the write and never by a clock;
* **the rule stays in s3Dgraphy.** Nothing here derives rights; the rows are the
  library's answer, kept;
* **the verdict is not saved.** `embargo_active` depends on today's date: it is
  removed before writing and recomputed at the date of the question by
  `rights_for` (`access.embargo_active`, the same reading the gate uses). An
  embargo that ends tomorrow is over tomorrow, whatever the photograph says.

**It decides nothing.** The gate still reads the graph through the digest
index, as before: a photograph is for asking (which rooms name this file, with
which licence, since when) and for surviving a restart, not for opening a door.
«In doubt, refuse» is kept by not letting a copy speak for the original.

Two archives behind one interface: **Postgres** (table `digest_rights`, the
database of the documents) when the permissions live there
(`permissions_store.backend`), and **memory** otherwise — which is what the
node without Postgres had before, the index itself. Writing to Postgres goes
through one background thread that keeps only the latest photograph per room:
the walk that produced it is never slowed by the database, and a database that
does not answer costs a log line, never a request.
"""

from __future__ import annotations

import json
import logging
import threading
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

log = logging.getLogger("stratigraph.digest_rights")

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS digest_rights (
    room_id    text   NOT NULL,
    digest     text   NOT NULL,
    revision   bigint NOT NULL,
    instance   text   NOT NULL,
    rights     jsonb  NOT NULL,
    written_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (room_id, digest)
);
CREATE INDEX IF NOT EXISTS digest_rights_digest ON digest_rights (digest);
"""

#: The keys that are a VERDICT, computed from today's date: never written.
VERDICTS = ("embargo_active",)


def facts_only(rights: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in (rights or {}).items() if k not in VERDICTS}


def with_verdict(rights: Dict[str, Any], today: Any = None) -> Dict[str, Any]:
    """The facts, with the verdict computed NOW (or at `today`)."""
    from .access import embargo_active
    out = dict(rights or {})
    out["embargo_active"] = embargo_active(out.get("embargo"), today=today)
    return out


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace(
        "+00:00", "Z")


class _Photo:
    """The interface: `write`, `forget`, `room`, `rooms_for`, `count`."""

    def write(self, room_id: str, revision: int, instance: str,
              rights: Dict[str, Dict[str, Any]]) -> None:  # pragma: no cover
        raise NotImplementedError

    def forget(self, room_id: str) -> None:  # pragma: no cover
        raise NotImplementedError

    def room(self, room_id: str) -> Optional[Tuple[int, str, Dict[str, Dict[str, Any]]]]:  # pragma: no cover
        """`(revision, instance, {digest: facts})` or None if never written."""
        raise NotImplementedError

    def rooms_for(self, digest: str) -> List[Tuple[str, int, Dict[str, Any]]]:  # pragma: no cover
        """`[(room, revision, facts)]` for every room whose photograph names it."""
        raise NotImplementedError

    def count(self) -> Dict[str, int]:  # pragma: no cover
        raise NotImplementedError

    def flush(self, timeout: float = 10.0) -> None:
        """Wait until every photograph handed in is written (tests, shutdown)."""

    def rights_for(self, digest: str, today: Any = None
                   ) -> List[Tuple[str, Dict[str, Any]]]:
        """`[(room, rights)]` with the verdict decided at the date of the question."""
        return [(room, with_verdict(facts, today))
                for room, _rev, facts in self.rooms_for(_norm(digest))]


class InMemoryDigestRights(_Photo):
    def __init__(self) -> None:
        self._rooms: Dict[str, Tuple[int, str, Dict[str, Dict[str, Any]]]] = {}
        self._lock = threading.Lock()

    def write(self, room_id, revision, instance, rights):
        clean = {_norm(d): facts_only(r) for d, r in (rights or {}).items() if _norm(d)}
        with self._lock:
            self._rooms[room_id] = (int(revision), str(instance),
                                    json.loads(json.dumps(clean)))

    def forget(self, room_id):
        with self._lock:
            self._rooms.pop(room_id, None)

    def room(self, room_id):
        with self._lock:
            got = self._rooms.get(room_id)
        return None if got is None else (got[0], got[1], json.loads(json.dumps(got[2])))

    def rooms_for(self, digest):
        want = _norm(digest)
        with self._lock:
            return sorted((room, rev, dict(entry[want]))
                          for room, (rev, _inst, entry) in self._rooms.items()
                          if want in entry)

    def count(self):
        with self._lock:
            return {"rooms": len(self._rooms),
                    "rows": sum(len(e) for _r, _i, e in self._rooms.values())}


class PostgresDigestRights(_Photo):
    """`digest_rights` in the documents' database, written by one thread."""

    def __init__(self, pool: Any) -> None:
        self.pool = pool
        self.dsn = getattr(pool, "conninfo", "") or ""
        with pool.connection() as conn:
            conn.execute(SCHEMA_SQL)
            conn.commit()
        self._pending: Dict[str, Optional[Tuple[int, str, Dict[str, Any]]]] = {}
        self._written: Dict[str, Tuple[int, str]] = {}
        self._cond = threading.Condition()
        self._busy = False
        self._thread: Optional[threading.Thread] = None

    # the writer ───────────────────────────────────────────────────────────
    def write(self, room_id, revision, instance, rights):
        clean = {_norm(d): facts_only(r) for d, r in (rights or {}).items() if _norm(d)}
        with self._cond:
            if self._written.get(room_id) == (int(revision), str(instance)) \
                    and room_id not in self._pending:
                return                         # this photograph is already there
            self._pending[room_id] = (int(revision), str(instance), clean)
            self._start()
            self._cond.notify_all()

    def forget(self, room_id):
        with self._cond:
            self._pending[room_id] = None      # None = delete the room's rows
            self._written.pop(room_id, None)
            self._start()
            self._cond.notify_all()

    def _start(self) -> None:
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._run, name="digest-rights",
                                            daemon=True)
            self._thread.start()

    def _run(self) -> None:
        while True:
            with self._cond:
                while not self._pending:
                    self._busy = False
                    self._cond.notify_all()
                    if not self._cond.wait(timeout=30):
                        if not self._pending:
                            self._thread = None
                            return
                room_id, photo = next(iter(self._pending.items()))
                del self._pending[room_id]
                self._busy = True
            try:
                self._write_now(room_id, photo)
                if photo is not None:
                    with self._cond:
                        self._written[room_id] = (photo[0], photo[1])
            except Exception as exc:  # noqa: BLE001 — a photograph, never a condition
                log.warning("digest_rights: the photograph of %r was not written (%s)",
                            room_id, exc)

    def _write_now(self, room_id: str,
                   photo: Optional[Tuple[int, str, Dict[str, Any]]]) -> None:
        with self.pool.connection() as conn:
            conn.execute("DELETE FROM digest_rights WHERE room_id = %s", (room_id,))
            if photo is not None:
                revision, instance, rights = photo
                with conn.cursor() as cur:
                    cur.executemany(
                        "INSERT INTO digest_rights (room_id, digest, revision, instance, "
                        "rights) VALUES (%s, %s, %s, %s, %s::jsonb)",
                        [(room_id, d, revision, instance,
                          json.dumps(r, ensure_ascii=False, default=str))
                         for d, r in rights.items()])
            conn.commit()

    def flush(self, timeout: float = 10.0) -> None:
        with self._cond:
            self._cond.wait_for(lambda: not self._pending and not self._busy,
                                timeout=timeout)

    # the reader ───────────────────────────────────────────────────────────
    def room(self, room_id):
        with self.pool.connection() as conn:
            rows = conn.execute("SELECT digest, revision, instance, rights FROM "
                                "digest_rights WHERE room_id = %s", (room_id,)).fetchall()
            conn.rollback()
        if not rows:
            return None
        return (int(rows[0][1]), str(rows[0][2]), {d: dict(r) for d, _v, _i, r in rows})

    def rooms_for(self, digest):
        with self.pool.connection() as conn:
            rows = conn.execute("SELECT room_id, revision, rights FROM digest_rights "
                                "WHERE digest = %s ORDER BY room_id",
                                (_norm(digest),)).fetchall()
            conn.rollback()
        return [(r, int(v), dict(x)) for r, v, x in rows]

    def count(self):
        with self.pool.connection() as conn:
            rooms_, rows = conn.execute(
                "SELECT count(DISTINCT room_id), count(*) FROM digest_rights").fetchone()
            conn.rollback()
        return {"rooms": int(rooms_), "rows": int(rows)}


def _norm(value: Any) -> str:
    text = str(value or "").strip()
    return (text.rsplit(":", 1)[-1] if ":" in text else text).lower()


def photo_from_env(environ: Optional[Dict[str, str]] = None) -> _Photo:
    from . import permissions_store as ps
    try:
        if ps.backend(environ) == ps.POSTGRES:
            return PostgresDigestRights(ps.pool_for(environ))
    except Exception as exc:  # noqa: BLE001 — a photograph: memory, said in the log
        log.warning("digest_rights: Postgres unavailable (%s) — kept in memory", exc)
    return InMemoryDigestRights()


def describe(photo: Any) -> str:
    return {
        "InMemoryDigestRights": "memory (the digest index itself; gone at restart)",
        "PostgresDigestRights": "postgres (digest_rights)",
    }.get(type(photo).__name__, type(photo).__name__)


#: This process's photograph, built on first use (no pool opened at import).
#: Tests replace it on the module: read it through `photo()`.
PHOTO: Optional[_Photo] = None
_PHOTO_LOCK = threading.Lock()


def photo() -> _Photo:
    global PHOTO
    if PHOTO is None:
        with _PHOTO_LOCK:
            if PHOTO is None:
                PHOTO = photo_from_env()
    return PHOTO


def photograph(room_id: str, revision: int, instance: str,
               rights: Dict[str, Dict[str, Any]]) -> None:
    """Called by the digest index when it has (re)built a room. An echo, never
    a condition: it does not raise."""
    try:
        photo().write(room_id, revision, instance, rights)
    except Exception as exc:  # noqa: BLE001
        log.warning("digest_rights: %s", exc)


def forget(room_id: str) -> None:
    try:
        photo().forget(room_id)
    except Exception as exc:  # noqa: BLE001
        log.warning("digest_rights: %s", exc)
