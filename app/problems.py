"""THE NODE'S REGISTER OF PROBLEMS (MICRO-DTC8, point 4; E.D. 26 Dec 2026: «un
log sul server sta registrando tutti i problemi così che mi aiuti in futuro
quando siamo operativi?»).

Until today a problem lived only in the container's log: gone when the
container is recreated, with no time, no order, and the same failure written a
thousand times. This register keeps them:

* **what goes in** — every 5xx answer (with its trace when an exception made
  it), every WARNING and ERROR line of the node's own modules (the loggers
  `stratigraph.*` and `app.*`), the faults of the rooms (DTC6, DTC8), the
  synchronisations that did not complete, the starts and the stops of the node,
  and — when E.D. switches it on — the errors the tools report
  (`POST /v1/problems/report`, OFF by default: `EM_PROBLEMS_CLIENTS=1`);
* **grouped** — the same problem is ONE entry: first time, last time, how many
  times, the node's version (the last, and the ones it was seen under), the
  route, the trace. Its **case number** (`P-1A2B3C4D`) is computed from what
  groups it, so it is known at once and it is given to whoever met the error
  (`X-EM-Problem` and `problem` in the 5xx answer);
* **no secrets, little personal data** — bodies of requests and contents of
  documents are never handed to it; tokens, passwords, keys, `Authorization`
  values, DSN passwords and query tokens are blanked in every text it keeps;
  ORCID iDs and e-mail addresses in a text become `<orcid>` / `<email>`; a
  person (only the tools' reports carry one) is kept as an INTERNAL id — a keyed
  hash with this node's own salt — and those ids expire
  (`EM_PROBLEMS_PEOPLE_DAYS`, 30);
* **it never slows the node, nor brings it down** — `record` only puts the event
  in a bounded queue (`EM_PROBLEMS_QUEUE`, 5000: beyond it events are counted
  and dropped); a thread writes them in batches; if the register cannot write,
  the node goes on, and `/v1/admin/problems` says how many writes failed. A
  size limit (`EM_PROBLEMS_MAX`, 5000 entries: the oldest by last time go
  first) and a retention (`EM_PROBLEMS_KEEP_DAYS`, 90 days since the last time)
  keep it small;
* **where** — Postgres (`node_problems`, the documents' database, its pool
  shared) when the node has one; else a JSON file beside the snapshots
  (`EM_PROBLEMS_DIR`, or `<EM_SNAPSHOT_DIR>/problems/problems.json`); else
  memory, which says it is not durable;
* **read** on the operator's page (Problems), with filters, «resolved», and the
  reopening that happens by itself when a resolved problem comes back; and in
  ONE file a person and an assistant can both read: `GET
  /v1/admin/problems/export` (Markdown, or `?format=json`).

`configure_stdout` gives the container's log lines a time and a level.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import pathlib
import queue
import re
import secrets
import sys
import threading
import time
import traceback
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional

ENV_KEEP_DAYS = "EM_PROBLEMS_KEEP_DAYS"
ENV_MAX = "EM_PROBLEMS_MAX"
ENV_QUEUE = "EM_PROBLEMS_QUEUE"
ENV_PEOPLE_DAYS = "EM_PROBLEMS_PEOPLE_DAYS"
ENV_DIR = "EM_PROBLEMS_DIR"
ENV_CLIENTS = "EM_PROBLEMS_CLIENTS"
ENV_SWITCH = "EM_PROBLEMS"

KINDS = ("http", "log", "room_fault", "sync", "lifecycle", "client")
LEVELS = ("INFO", "WARNING", "ERROR", "CRITICAL")

MESSAGE_MAX = 1000
TRACE_MAX = 8000
PEOPLE_MAX = 20
VERSIONS_MAX = 10

#: the loggers whose WARNING/ERROR lines are the node's own
OWN_LOGGERS = ("stratigraph", "app", "StratiGraph Server")


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def _iso(moment: Optional[datetime]) -> Optional[str]:
    if moment is None:
        return None
    return moment.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace(
        "+00:00", "Z")


def _parse(value: Any) -> Optional[datetime]:
    if isinstance(value, datetime):
        return value
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _int_env(name: str, default: int) -> int:
    try:
        value = int(os.environ.get(name, "") or default)
        return value if value > 0 else default
    except ValueError:
        return default


def enabled() -> bool:
    return os.environ.get(ENV_SWITCH, "1").strip() != "0"


def clients_enabled() -> bool:
    return os.environ.get(ENV_CLIENTS, "0").strip() == "1"


# ── no secrets ───────────────────────────────────────────────────────────────

_SCRUB = [
    # Authorization: Bearer …, Basic …
    (re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}"), r"\1 <secret>"),
    # JWT-looking strings
    (re.compile(r"\beyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]*"), "<token>"),
    # user:password@ in URLs and DSNs
    (re.compile(r"(?i)(\b[a-z][a-z0-9+.-]*://[^\s:/@]+:)[^\s@/]+@"), r"\1<secret>@"),
    # key=value and key: value for the words that name secrets
    (re.compile(r"(?i)\b([\w.-]*(?:password|passwd|pwd|secret|token|api[_-]?key|"
                r"access[_-]?key|private[_-]?key|authorization|cookie|session)"
                r"[\w.-]*)(\s*[=:]\s*|\"\s*:\s*\")([^\s&,;\"'}]+)"),
     r"\1\2<secret>"),
    # PEM blocks
    (re.compile(r"-----BEGIN [A-Z ]+-----.*?-----END [A-Z ]+-----", re.S), "<secret>"),
    # ORCID iDs and e-mail addresses: people, not problems
    (re.compile(r"\b\d{4}-\d{4}-\d{4}-\d{3}[\dX]\b"), "<orcid>"),
    (re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b"), "<email>"),
]


def scrub(text: Any, limit: int = MESSAGE_MAX) -> str:
    """The text with what must never be kept blanked, and cut to `limit`."""
    if text is None:
        return ""
    out = str(text)
    for pattern, replacement in _SCRUB:
        out = pattern.sub(replacement, out)
    if len(out) > limit:
        out = out[: limit - 1] + "…"
    return out


#: what makes two messages the same problem: numbers, hex runs, quoted values
_VARIABLE = [
    (re.compile(r"'[^']*'|\"[^\"]*\""), "'…'"),
    (re.compile(r"\b[0-9a-f]{8,}\b", re.I), "<hex>"),
    (re.compile(r"\b\d+(?:\.\d+)?\b"), "<n>"),
]


def shape(text: str) -> str:
    out = text
    for pattern, replacement in _VARIABLE:
        out = pattern.sub(replacement, out)
    return out[:300]


def trace_of(exc: Optional[BaseException] = None, exc_info: Any = None) -> str:
    """The trace — frames and the exception's line — scrubbed and cut. No
    locals, never: they are where request bodies and documents live."""
    try:
        if exc_info and exc_info[0] is not None:
            lines = traceback.format_exception(*exc_info)
        elif exc is not None:
            lines = traceback.format_exception(type(exc), exc, exc.__traceback__)
        else:
            return ""
    except Exception:  # noqa: BLE001
        return ""
    return scrub("".join(lines), TRACE_MAX)


def _frames_key(exc_info: Any) -> str:
    """Where it happened, without line numbers (an edit elsewhere in the file
    must not split one problem into two): module:function of the last frames."""
    try:
        tb = exc_info[2]
        frames = traceback.extract_tb(tb)[-4:]
        return "|".join(f"{pathlib.Path(f.filename).name}:{f.name}" for f in frames)
    except Exception:  # noqa: BLE001
        return ""


def case_number(fingerprint: str) -> str:
    return "P-" + fingerprint[:8].upper()


def fingerprint_of(*parts: Any) -> str:
    return hashlib.sha256("\x1f".join(str(p or "") for p in parts).encode()).hexdigest()


# ── the event ────────────────────────────────────────────────────────────────

def event(kind: str, level: str, message: str, *, key: str = "", route: str = "",
          logger: str = "", trace: str = "", status: Optional[int] = None,
          person: Optional[str] = None, detail: Optional[Dict[str, Any]] = None,
          at: Optional[datetime] = None) -> Dict[str, Any]:
    """One occurrence. `key` is what groups it (defaults to the shape of the
    message); the case number comes from kind, logger, route and key."""
    message = scrub(message)
    grouping = key or shape(message)
    fp = fingerprint_of(kind, logger, route, grouping)
    return {"fingerprint": fp, "case": case_number(fp), "kind": kind,
            "level": level if level in LEVELS else "ERROR", "logger": logger,
            "route": route, "message": message, "trace": scrub(trace, TRACE_MAX),
            "status": status, "person": person,
            "detail": {k: scrub(v, 300) if isinstance(v, str) else v
                       for k, v in (detail or {}).items()},
            "at": at or _now()}


# ── the stores ───────────────────────────────────────────────────────────────

class _Store:
    durable = True

    def describe(self) -> str:  # pragma: no cover
        raise NotImplementedError

    def merge(self, entries: List[Dict[str, Any]]) -> None:  # pragma: no cover
        raise NotImplementedError

    def all(self) -> List[Dict[str, Any]]:  # pragma: no cover
        raise NotImplementedError

    def get(self, case: str) -> Optional[Dict[str, Any]]:
        return next((e for e in self.all() if e["case"] == case), None)

    def set_status(self, case: str, status: str, *, by: Optional[str],
                   note: str = "") -> Optional[Dict[str, Any]]:  # pragma: no cover
        raise NotImplementedError

    def prune(self, *, keep_days: int, max_entries: int,
              people_days: int) -> int:  # pragma: no cover
        raise NotImplementedError

    def salt(self) -> bytes:  # pragma: no cover
        raise NotImplementedError


def _fold(old: Optional[Dict[str, Any]], new: Dict[str, Any]) -> Dict[str, Any]:
    """One entry, with an occurrence (or a batch of them) folded in. A resolved
    problem that comes back is OPEN again, and says how many times."""
    if old is None:
        return dict(new)
    out = dict(old)
    first, last = _parse(old.get("first_seen")), _parse(old.get("last_seen"))
    nfirst, nlast = _parse(new.get("first_seen")), _parse(new.get("last_seen"))
    out["first_seen"] = _iso(min(d for d in (first, nfirst) if d) if (first or nfirst) else None)
    out["last_seen"] = _iso(max(d for d in (last, nlast) if d) if (last or nlast) else None)
    out["count"] = int(old.get("count") or 0) + int(new.get("count") or 0)
    for key in ("message", "trace", "status", "level", "node_version"):
        if new.get(key):
            out[key] = new[key]
    versions = list(old.get("versions") or [])
    for v in new.get("versions") or []:
        if v not in versions:
            versions.append(v)
    out["versions"] = versions[-VERSIONS_MAX:]
    people = dict(old.get("people") or {})
    people.update(new.get("people") or {})
    if len(people) > PEOPLE_MAX:
        people = dict(sorted(people.items(), key=lambda kv: kv[1])[-PEOPLE_MAX:])
    out["people"] = people
    detail = dict(old.get("detail") or {})
    detail.update(new.get("detail") or {})
    out["detail"] = detail
    if old.get("status") == "resolved" and new.get("count"):
        out["status"] = "open"
        out["reopened"] = int(old.get("reopened") or 0) + 1
        out["reopened_at"] = new.get("last_seen")
    return out


class MemoryStore(_Store):
    durable = False

    def __init__(self) -> None:
        self._entries: Dict[str, Dict[str, Any]] = {}
        self._lock = threading.Lock()
        self._salt = secrets.token_bytes(32)

    def describe(self) -> str:
        return "memory (not durable)"

    def merge(self, entries):
        with self._lock:
            for e in entries:
                self._entries[e["fingerprint"]] = _fold(self._entries.get(e["fingerprint"]), e)
            self._after_merge()

    def _after_merge(self) -> None:
        pass

    def all(self):
        with self._lock:
            return [json.loads(json.dumps(e)) for e in self._entries.values()]

    def set_status(self, case, status, *, by, note=""):
        with self._lock:
            for e in self._entries.values():
                if e["case"] == case:
                    e["status"] = status
                    e["status_at"] = _iso(_now())
                    e["status_by"] = by
                    e["status_note"] = scrub(note, 300)
                    self._after_merge()
                    return dict(e)
        return None

    def prune(self, *, keep_days, max_entries, people_days):
        now = _now()
        dropped = 0
        with self._lock:
            for fp, e in list(self._entries.items()):
                last = _parse(e.get("last_seen")) or now
                if last < now - timedelta(days=keep_days):
                    del self._entries[fp]
                    dropped += 1
                    continue
                people = e.get("people") or {}
                e["people"] = {p: t for p, t in people.items()
                               if (_parse(t) or now) >= now - timedelta(days=people_days)}
            if len(self._entries) > max_entries:
                order = sorted(self._entries.values(), key=lambda e: e.get("last_seen") or "")
                for e in order[: len(self._entries) - max_entries]:
                    del self._entries[e["fingerprint"]]
                    dropped += 1
            self._after_merge()
        return dropped

    def salt(self):
        return self._salt


class FileStore(MemoryStore):
    """One JSON file, written whole through a temporary file and a rename."""

    durable = True

    def __init__(self, path: os.PathLike) -> None:
        super().__init__()
        self.path = pathlib.Path(path)
        if self.path.is_file():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                self._entries = {e["fingerprint"]: e for e in data.get("entries") or []}
                if data.get("salt"):
                    self._salt = bytes.fromhex(data["salt"])
            except Exception:  # noqa: BLE001 — a register that does not read
                bad = self.path.with_name(self.path.name + ".unreadable")
                try:
                    self.path.replace(bad)
                except OSError:
                    pass
                sys.stderr.write(f"problems: {self.path} did not read; kept as {bad}\n")
        self._write()

    def describe(self) -> str:
        return str(self.path)

    def _after_merge(self) -> None:
        self._write()

    def _write(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"salt": self._salt.hex(),
                                   "entries": list(self._entries.values())},
                                  ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.path)


SCHEMA = """
CREATE TABLE IF NOT EXISTS node_problems (
    fingerprint  text PRIMARY KEY,
    case_no      text NOT NULL,
    kind         text NOT NULL,
    level        text NOT NULL,
    logger       text NOT NULL DEFAULT '',
    route        text NOT NULL DEFAULT '',
    message      text NOT NULL DEFAULT '',
    trace        text NOT NULL DEFAULT '',
    status_code  integer,
    first_seen   timestamptz NOT NULL,
    last_seen    timestamptz NOT NULL,
    count        bigint NOT NULL DEFAULT 0,
    node_version text NOT NULL DEFAULT '',
    versions     jsonb NOT NULL DEFAULT '[]'::jsonb,
    people       jsonb NOT NULL DEFAULT '{}'::jsonb,
    detail       jsonb NOT NULL DEFAULT '{}'::jsonb,
    status       text NOT NULL DEFAULT 'open',
    status_at    timestamptz,
    status_by    text,
    status_note  text,
    reopened     integer NOT NULL DEFAULT 0,
    reopened_at  timestamptz
);
CREATE INDEX IF NOT EXISTS node_problems_last ON node_problems (last_seen DESC);
CREATE INDEX IF NOT EXISTS node_problems_case ON node_problems (case_no);
CREATE TABLE IF NOT EXISTS node_problems_salt (
    one   boolean PRIMARY KEY DEFAULT true CHECK (one),
    salt  bytea NOT NULL
);
"""

_COLUMNS = ("fingerprint", "case_no", "kind", "level", "logger", "route", "message",
            "trace", "status_code", "first_seen", "last_seen", "count",
            "node_version", "versions", "people", "detail", "status", "status_at",
            "status_by", "status_note", "reopened", "reopened_at")


class PostgresStore(_Store):
    def __init__(self, pool: Any) -> None:
        self._pool = pool
        with pool.connection() as conn:
            conn.execute(SCHEMA)
            conn.commit()
        self._salt: Optional[bytes] = None

    def describe(self) -> str:
        return "postgres (node_problems)"

    def _row(self, row: Any) -> Dict[str, Any]:
        e = dict(zip(_COLUMNS, row))
        return {"fingerprint": e["fingerprint"], "case": e["case_no"], "kind": e["kind"],
                "level": e["level"], "logger": e["logger"], "route": e["route"],
                "message": e["message"], "trace": e["trace"], "status_code": e["status_code"],
                "first_seen": _iso(e["first_seen"]), "last_seen": _iso(e["last_seen"]),
                "count": int(e["count"]), "node_version": e["node_version"],
                "versions": e["versions"] or [], "people": e["people"] or {},
                "detail": e["detail"] or {}, "status": e["status"],
                "status_at": _iso(e["status_at"]), "status_by": e["status_by"],
                "status_note": e["status_note"], "reopened": e["reopened"],
                "reopened_at": _iso(e["reopened_at"])}

    def merge(self, entries):
        from psycopg.types.json import Jsonb  # type: ignore
        with self._pool.connection() as conn:
            for e in entries:
                cur = conn.execute(f"SELECT {', '.join(_COLUMNS)} FROM node_problems "
                                   f"WHERE fingerprint = %s FOR UPDATE", (e["fingerprint"],))
                found = cur.fetchone()
                old = self._row(found) if found else None
                new = _fold(old, e)
                conn.execute(
                    "INSERT INTO node_problems (fingerprint, case_no, kind, level, logger, "
                    "route, message, trace, status_code, first_seen, last_seen, count, "
                    "node_version, versions, people, detail, status, reopened, reopened_at) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
                    "ON CONFLICT (fingerprint) DO UPDATE SET level = EXCLUDED.level, "
                    "message = EXCLUDED.message, trace = EXCLUDED.trace, "
                    "status_code = EXCLUDED.status_code, first_seen = EXCLUDED.first_seen, "
                    "last_seen = EXCLUDED.last_seen, count = EXCLUDED.count, "
                    "node_version = EXCLUDED.node_version, versions = EXCLUDED.versions, "
                    "people = EXCLUDED.people, detail = EXCLUDED.detail, "
                    "status = EXCLUDED.status, reopened = EXCLUDED.reopened, "
                    "reopened_at = EXCLUDED.reopened_at",
                    (new["fingerprint"], new["case"], new["kind"], new["level"],
                     new.get("logger") or "", new.get("route") or "",
                     new.get("message") or "", new.get("trace") or "",
                     new.get("status_code"), new["first_seen"], new["last_seen"],
                     new["count"], new.get("node_version") or "",
                     Jsonb(new.get("versions") or []), Jsonb(new.get("people") or {}),
                     Jsonb(new.get("detail") or {}), new.get("status") or "open",
                     int(new.get("reopened") or 0), new.get("reopened_at")))
            conn.commit()

    def all(self):
        with self._pool.connection() as conn:
            rows = conn.execute(f"SELECT {', '.join(_COLUMNS)} FROM node_problems "
                                f"ORDER BY last_seen DESC").fetchall()
            conn.rollback()
        return [self._row(r) for r in rows]

    def get(self, case):
        with self._pool.connection() as conn:
            row = conn.execute(f"SELECT {', '.join(_COLUMNS)} FROM node_problems "
                               f"WHERE case_no = %s", (case,)).fetchone()
            conn.rollback()
        return self._row(row) if row else None

    def set_status(self, case, status, *, by, note=""):
        with self._pool.connection() as conn:
            conn.execute("UPDATE node_problems SET status = %s, status_at = now(), "
                         "status_by = %s, status_note = %s WHERE case_no = %s",
                         (status, by, scrub(note, 300), case))
            conn.commit()
        return self.get(case)

    def prune(self, *, keep_days, max_entries, people_days):
        from psycopg.types.json import Jsonb  # type: ignore
        with self._pool.connection() as conn:
            dropped = conn.execute(
                "DELETE FROM node_problems WHERE last_seen < now() - make_interval(days => %s)",
                (keep_days,)).rowcount
            dropped += conn.execute(
                "DELETE FROM node_problems WHERE fingerprint IN (SELECT fingerprint FROM "
                "node_problems ORDER BY last_seen DESC OFFSET %s)", (max_entries,)).rowcount
            limit = _now() - timedelta(days=people_days)
            rows = conn.execute("SELECT fingerprint, people FROM node_problems "
                                "WHERE people <> '{}'::jsonb").fetchall()
            for fp, people in rows:
                kept = {p: t for p, t in (people or {}).items()
                        if (_parse(t) or limit) >= limit}
                if kept != people:
                    conn.execute("UPDATE node_problems SET people = %s WHERE fingerprint = %s",
                                 (Jsonb(kept), fp))
            conn.commit()
        return int(dropped or 0)

    def salt(self):
        if self._salt is None:
            with self._pool.connection() as conn:
                conn.execute("INSERT INTO node_problems_salt (one, salt) VALUES (true, %s) "
                             "ON CONFLICT DO NOTHING", (secrets.token_bytes(32),))
                row = conn.execute("SELECT salt FROM node_problems_salt").fetchone()
                conn.commit()
            self._salt = bytes(row[0])
        return self._salt


def store_from_env(environ: Optional[Dict[str, str]] = None) -> _Store:
    env = environ if environ is not None else os.environ
    from . import documents as docs

    dsn = docs.dsn_from_env(env)
    if dsn:
        try:
            from .permissions_store import pool_for
            return PostgresStore(pool_for(env))
        except Exception as exc:  # noqa: BLE001 — the register never stops the node
            sys.stderr.write(f"problems: Postgres not usable ({type(exc).__name__}); "
                             f"a file or memory instead\n")
    root = env.get(ENV_DIR)
    if not root and env.get("EM_SNAPSHOT_DIR"):
        root = str(pathlib.Path(env["EM_SNAPSHOT_DIR"]) / "problems")
    if root:
        try:
            return FileStore(pathlib.Path(root) / "problems.json")
        except Exception as exc:  # noqa: BLE001
            sys.stderr.write(f"problems: {root} not usable ({exc}); memory instead\n")
    return MemoryStore()


# ── the register: a queue, a writer, and the questions ───────────────────────

class Register:
    def __init__(self, store: Optional[_Store] = None, *, version: str = "",
                 start: bool = True) -> None:
        self._store = store
        self.version = version
        self._queue: "queue.Queue[Dict[str, Any]]" = queue.Queue(
            maxsize=_int_env(ENV_QUEUE, 5000))
        self.dropped = 0
        self.write_failures = 0
        self.last_failure: Optional[str] = None
        self.written = 0
        self._last_prune = 0.0
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._start = start

    @property
    def store(self) -> _Store:
        if self._store is None:
            with self._lock:
                if self._store is None:
                    self._store = store_from_env()
        return self._store

    # the one thing the node calls, from anywhere, never blocking
    def record(self, occurrence: Dict[str, Any]) -> None:
        try:
            self._queue.put_nowait(occurrence)
        except queue.Full:
            self.dropped += 1
            return
        except Exception:  # noqa: BLE001
            return
        if self._start and self._thread is None:
            self._spawn()

    def _spawn(self) -> None:
        with self._lock:
            if self._thread is not None:
                return
            self._thread = threading.Thread(target=self._run, name="problems-writer",
                                            daemon=True)
            self._thread.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                first = self._queue.get(timeout=1.0)
            except queue.Empty:
                continue
            batch = [first]
            time.sleep(0.2)                      # let a burst gather
            while len(batch) < 1000:
                try:
                    batch.append(self._queue.get_nowait())
                except queue.Empty:
                    break
            self._write(batch)

    def flush(self) -> None:
        """Write what is queued now, in this thread (tests, shutdown)."""
        batch = []
        while True:
            try:
                batch.append(self._queue.get_nowait())
            except queue.Empty:
                break
        if batch:
            self._write(batch)

    def stop(self) -> None:
        self._stop.set()
        self.flush()

    def _write(self, batch: List[Dict[str, Any]]) -> None:
        try:
            grouped: Dict[str, Dict[str, Any]] = {}
            salt = None
            for occ in batch:
                at = occ.get("at") or _now()
                people = {}
                if occ.get("person"):
                    if salt is None:
                        salt = self.store.salt()
                    people = {internal_id(occ["person"], salt): _iso(at)}
                entry = {"fingerprint": occ["fingerprint"], "case": occ["case"],
                         "kind": occ["kind"], "level": occ["level"],
                         "logger": occ.get("logger") or "", "route": occ.get("route") or "",
                         "message": occ.get("message") or "", "trace": occ.get("trace") or "",
                         "status_code": occ.get("status"), "first_seen": _iso(at),
                         "last_seen": _iso(at), "count": 1,
                         "node_version": self.version,
                         "versions": [self.version] if self.version else [],
                         "people": people, "detail": occ.get("detail") or {},
                         "status": "open", "reopened": 0}
                grouped[entry["fingerprint"]] = _fold(grouped.get(entry["fingerprint"]), entry)
            self.store.merge(list(grouped.values()))
            self.written += len(batch)
            if time.monotonic() - self._last_prune > 3600:
                self._last_prune = time.monotonic()
                self.prune()
        except Exception as exc:  # noqa: BLE001 — the node goes on
            self.write_failures += 1
            self.last_failure = f"{_iso(_now())} {type(exc).__name__}: {scrub(exc, 200)}"
            try:
                sys.stderr.write(f"problems: could not write {len(batch)} event(s): "
                                 f"{type(exc).__name__}\n")
            except Exception:  # noqa: BLE001
                pass

    def prune(self) -> int:
        return self.store.prune(keep_days=_int_env(ENV_KEEP_DAYS, 90),
                                max_entries=_int_env(ENV_MAX, 5000),
                                people_days=_int_env(ENV_PEOPLE_DAYS, 30))

    def state(self) -> Dict[str, Any]:
        try:
            where = self.store.describe()
            durable = self.store.durable
        except Exception as exc:  # noqa: BLE001
            where, durable = f"unavailable ({type(exc).__name__})", False
        return {"store": where, "durable": durable, "queued": self._queue.qsize(),
                "dropped": self.dropped, "written": self.written,
                "write_failures": self.write_failures, "last_failure": self.last_failure,
                "keep_days": _int_env(ENV_KEEP_DAYS, 90),
                "max_entries": _int_env(ENV_MAX, 5000),
                "people_days": _int_env(ENV_PEOPLE_DAYS, 30),
                "clients": clients_enabled()}

    # ── the questions of the operator's page ────────────────────────────────

    def list(self, *, status: str = "open", kind: str = "", level: str = "",
             route: str = "", q: str = "", since: str = "",
             limit: int = 200) -> List[Dict[str, Any]]:
        rows = self.store.all()
        moment = _parse(since)
        out = []
        for e in rows:
            if status in ("open", "resolved") and e.get("status") != status:
                continue
            if kind and e.get("kind") != kind:
                continue
            if level and e.get("level") != level.upper():
                continue
            if route and route not in (e.get("route") or ""):
                continue
            if q and q.lower() not in (" ".join(str(e.get(k) or "") for k in
                                                ("message", "case", "logger", "route"))).lower():
                continue
            if moment and (_parse(e.get("last_seen")) or moment) < moment:
                continue
            out.append(e)
        out.sort(key=lambda e: e.get("last_seen") or "", reverse=True)
        return out[:max(1, min(limit, 5000))]

    def get(self, case: str) -> Optional[Dict[str, Any]]:
        return self.store.get(case.upper())

    def set_status(self, case: str, status: str, *, by: Optional[str],
                   note: str = "") -> Optional[Dict[str, Any]]:
        self.flush()
        return self.store.set_status(case.upper(), status, by=by, note=note)


def internal_id(person: str, salt: bytes) -> str:
    """A person as this node's internal id: a keyed hash with its own salt —
    the same person is the same id here, and the id says nothing elsewhere."""
    return "u-" + hmac.new(salt, str(person).strip().lower().encode(),
                           hashlib.sha256).hexdigest()[:12]


#: the register of this process (`main` sets its version and starts it)
REGISTER = Register(start=True)


def record(occurrence: Dict[str, Any]) -> None:
    if enabled():
        REGISTER.record(occurrence)


# ── the logging handler: WARNING and ERROR of the node's own modules ─────────

class ProblemHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__(level=logging.WARNING)
        self._inside = threading.local()

    def emit(self, record: logging.LogRecord) -> None:
        if getattr(self._inside, "busy", False):
            return
        name = record.name or ""
        if not name.startswith(OWN_LOGGERS):
            return
        if getattr(record, "problem_skip", False):
            return
        self._inside.busy = True
        try:
            kind = getattr(record, "problem_kind", None) or "log"
            # grouped by the FORMAT, not the interpolated line: «room %r does
            # not read» is one problem whichever room it names (the room goes
            # into the detail when the caller gives it)
            key = str(record.msg) if isinstance(record.msg, str) else ""
            key = str(getattr(record, "problem_key", "") or key)
            frames = _frames_key(record.exc_info) if record.exc_info else ""
            try:
                message = record.getMessage()
            except Exception:  # noqa: BLE001
                message = str(record.msg)
            detail = dict(getattr(record, "problem_detail", None) or {})
            record_trace = trace_of(exc_info=record.exc_info) if record.exc_info else ""
            occ = event(kind, record.levelname, message, key=f"{key}|{frames}",
                        logger=name, trace=record_trace, detail=detail,
                        route=str(getattr(record, "problem_route", "") or ""))
            record_fn = record_hook or globals()["record"]
            record_fn(occ)
        except Exception:  # noqa: BLE001 — never louder than what it records
            pass
        finally:
            self._inside.busy = False


record_hook = None
HANDLER = ProblemHandler()


def install_handler() -> None:
    root = logging.getLogger()
    if HANDLER not in root.handlers:
        root.addHandler(HANDLER)


# ── the container's lines: a time and a level ────────────────────────────────

LINE_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


class _UTCFormatter(logging.Formatter):
    converter = time.gmtime

    def formatTime(self, record, datefmt=None):  # noqa: N802
        return time.strftime("%Y-%m-%dT%H:%M:%S", self.converter(record.created)) + \
            f".{int(record.msecs):03d}Z"


def configure_stdout() -> None:
    """Every line on the container's output with an ISO time (UTC) and its
    level: the node's own loggers through a handler of their own on the root
    (INFO and up, `EM_LOG_LEVEL`), uvicorn's through their own handlers, whose
    formatter is replaced. Done once; a root that already has a stream handler
    (somebody configured logging) is left alone."""
    formatter = _UTCFormatter(LINE_FORMAT)
    root = logging.getLogger()
    level = getattr(logging, os.environ.get("EM_LOG_LEVEL", "INFO").upper(), logging.INFO)
    if not any(isinstance(h, logging.StreamHandler) and not isinstance(h, ProblemHandler)
               and getattr(h, "_em_stdout", False) for h in root.handlers):
        if not any(type(h) is logging.StreamHandler for h in root.handlers):
            stream = logging.StreamHandler(sys.stderr)
            stream._em_stdout = True  # type: ignore[attr-defined]
            stream.setFormatter(formatter)
            stream.setLevel(level)
            root.addHandler(stream)
    for name in OWN_LOGGERS:
        logger = logging.getLogger(name)
        if logger.level == logging.NOTSET or logger.level > level:
            logger.setLevel(level)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        for handler in logging.getLogger(name).handlers:
            handler.setFormatter(formatter)


# ── the one file ─────────────────────────────────────────────────────────────

def export_markdown(entries: Iterable[Dict[str, Any]], *, node: str, version: str,
                    state: Dict[str, Any], filters: Dict[str, Any]) -> str:
    entries = list(entries)
    lines = [f"# Problems of the node {node}", "",
             f"- exported: {_iso(_now())}",
             f"- node version: {version}",
             f"- register: {state.get('store')} (kept {state.get('keep_days')} days "
             f"after the last time, at most {state.get('max_entries')} entries)",
             f"- filters: " + (", ".join(f"{k}={v}" for k, v in filters.items() if v)
                               or "none"),
             f"- entries: {len(entries)}", "",
             "Each entry is ONE problem, however many times it happened. Texts are "
             "scrubbed: no tokens, passwords, request bodies or document contents; "
             "people appear only as this node's internal ids.", ""]
    for e in entries:
        lines += [f"## {e['case']} · {e['kind']} · {e['level']} · {e.get('status')}", "",
                  f"- message: {e.get('message')}",
                  f"- first seen: {e.get('first_seen')} · last seen: {e.get('last_seen')} "
                  f"· times: {e.get('count')}",
                  f"- node version: {e.get('node_version') or '—'} "
                  f"(seen under: {', '.join(e.get('versions') or []) or '—'})"]
        if e.get("route"):
            lines.append(f"- route: {e['route']}"
                         + (f" (status {e['status_code']})" if e.get("status_code") else ""))
        if e.get("logger"):
            lines.append(f"- logger: {e['logger']}")
        if e.get("reopened"):
            lines.append(f"- reopened {e['reopened']} time(s), last at {e.get('reopened_at')}")
        if e.get("status") == "resolved":
            lines.append(f"- resolved at {e.get('status_at')}"
                         + (f": {e['status_note']}" if e.get("status_note") else ""))
        if e.get("detail"):
            lines.append(f"- detail: `{json.dumps(e['detail'], ensure_ascii=False)}`")
        if e.get("people"):
            lines.append(f"- people (internal ids): {', '.join(sorted(e['people']))}")
        if e.get("trace"):
            lines += ["", "```", e["trace"].rstrip(), "```"]
        lines.append("")
    return "\n".join(lines)
