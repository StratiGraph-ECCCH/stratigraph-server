"""LA VERIFICA DEL DEPOSITO (MICRO-LF2, punto 5; E.D. 26 dic 2026).

Un giro lento, in sottofondo, che **rilegge i byte** di ogni file che il nodo
tiene e ne ricalcola l'impronta. Il nome di un file è la sua impronta: se i byte
non la danno più, il file è guasto (un disco che marcisce, un oggetto troncato,
un bucket toccato a mano) e il nodo lo deve dire prima che qualcuno lo chieda.

* **Lento e regolabile.** Al più `EM_STORE_CHECK_MBPS` MB al secondo (8 se
  non detto), un file alla volta, a pezzi da 1 MiB; ogni file al più una volta
  ogni `EM_STORE_CHECK_DAYS` giorni (30); un giro ogni
  `EM_STORE_CHECK_EVERY` minuti (60), il primo `EM_STORE_CHECK_START`
  secondi dopo l'accensione (600). `EM_STORE_CHECK=0` lo spegne.
* **Chi prima.** I file mai verificati, poi quelli verificati da più tempo.
* **Che cosa conta.** I file che il nodo sa di tenere: il registro delle case
  (`asset_homes`) e, dove lo store sa elencarsi, lo store stesso.
* **Il guasto va nel registro dei problemi** (DTC8): una riga ERROR del logger
  `stratigraph.store`, una voce per file (`problem_key`), con l'impronta, la
  dimensione e che cosa si è letto.
* **Quando ogni file è stato verificato l'ultima volta** si legge in
  `GET /v1/admin/store-check` (e, file per file, in «Quali di questi hai?»).

Le verifiche stanno in Postgres (`asset_verified`) quando i documenti stanno
lì, altrimenti in un file (`EM_STORE_CHECK_DIR` o
`<EM_SNAPSHOT_DIR>/store-check/verified.json`), altrimenti in memoria.
"""

from __future__ import annotations

import asyncio
import datetime as _dt
import hashlib
import json
import logging
import os
import pathlib
import threading
import time
from typing import Any, Callable, Dict, Iterable, List, Optional

from fastapi import Query, Request

log = logging.getLogger("stratigraph.store")

PIECE = 1024 * 1024
TABLE = "asset_verified"


def _num(name: str, default: float) -> float:
    try:
        return float(str(os.environ.get(name, default)).strip())
    except ValueError:
        return float(default)


def enabled() -> bool:
    return os.environ.get("EM_STORE_CHECK", "1") != "0"


def settings() -> Dict[str, Any]:
    return {"enabled": enabled(),
            "mbps": max(0.1, _num("EM_STORE_CHECK_MBPS", 8)),
            "days": max(0.0, _num("EM_STORE_CHECK_DAYS", 30)),
            "every_minutes": max(1.0, _num("EM_STORE_CHECK_EVERY", 60)),
            "start_seconds": max(0.0, _num("EM_STORE_CHECK_START", 600))}


def _now() -> _dt.datetime:
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0)


def _iso(when: _dt.datetime) -> str:
    return when.isoformat().replace("+00:00", "Z")


def _parse(text: Any) -> Optional[_dt.datetime]:
    try:
        return _dt.datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def _hex(ref: str) -> str:
    return str(ref).rsplit(":", 1)[-1].lower()


# ── where the verifications are kept ─────────────────────────────────────────

class MemoryRecords:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._data: Dict[str, Dict[str, Any]] = {}

    def describe(self) -> str:
        return "memory (not durable)"

    def get(self, key: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            found = self._data.get(key)
        return dict(found) if found else None

    def many(self, keys: Iterable[str]) -> Dict[str, Dict[str, Any]]:
        with self._lock:
            return {k: dict(self._data[k]) for k in keys if k in self._data}

    def all(self) -> Dict[str, Dict[str, Any]]:
        with self._lock:
            return {k: dict(v) for k, v in self._data.items()}

    def put(self, key: str, entry: Dict[str, Any]) -> None:
        with self._lock:
            self._data[key] = dict(entry)
            self._save()

    def _save(self) -> None:
        pass


class FileRecords(MemoryRecords):
    def __init__(self, path: os.PathLike) -> None:
        super().__init__()
        self.path = pathlib.Path(path)
        if self.path.is_file():
            try:
                self._data = json.loads(self.path.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001 — a record that does not read: anew
                log.error("the store check's record %s does not read: starting anew",
                          self.path)
                self._data = {}

    def describe(self) -> str:
        return f"file ({self.path})"

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._data, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path)


class PostgresRecords:
    def __init__(self, pool: Any) -> None:
        self._pool = pool
        with pool.connection() as conn:
            conn.execute(f"CREATE TABLE IF NOT EXISTS {TABLE} ("
                         f"digest text PRIMARY KEY, entry jsonb NOT NULL, "
                         f"written_at timestamptz NOT NULL DEFAULT now())")
            conn.commit()

    def describe(self) -> str:
        return f"postgres ({TABLE})"

    def get(self, key):
        with self._pool.connection() as conn:
            row = conn.execute(f"SELECT entry FROM {TABLE} WHERE digest = %s",
                               (key,)).fetchone()
        return dict(row[0]) if row else None

    def many(self, keys):
        keys = list(keys)
        if not keys:
            return {}
        with self._pool.connection() as conn:
            rows = conn.execute(f"SELECT digest, entry FROM {TABLE} "
                                f"WHERE digest = ANY(%s)", (keys,)).fetchall()
        return {k: dict(v) for k, v in rows}

    def all(self):
        with self._pool.connection() as conn:
            rows = conn.execute(f"SELECT digest, entry FROM {TABLE}").fetchall()
        return {k: dict(v) for k, v in rows}

    def put(self, key, entry):
        from psycopg.types.json import Jsonb  # type: ignore
        with self._pool.connection() as conn:
            conn.execute(f"INSERT INTO {TABLE} (digest, entry) VALUES (%s, %s) "
                         f"ON CONFLICT (digest) DO UPDATE SET entry = EXCLUDED.entry, "
                         f"written_at = now()", (key, Jsonb(entry)))
            conn.commit()


def records_from_env(environ: Optional[Dict[str, str]] = None):
    env = environ if environ is not None else os.environ
    from . import documents as docs
    if docs.dsn_from_env(env):
        try:
            from .permissions_store import pool_for
            return PostgresRecords(pool_for(env))
        except Exception as exc:  # noqa: BLE001
            log.error("store check: Postgres not usable (%s): a file or memory "
                      "instead", type(exc).__name__)
    root = env.get("EM_STORE_CHECK_DIR")
    if not root and env.get("EM_SNAPSHOT_DIR"):
        root = str(pathlib.Path(env["EM_SNAPSHOT_DIR"]) / "store-check")
    if root:
        try:
            return FileRecords(pathlib.Path(root) / "verified.json")
        except Exception as exc:  # noqa: BLE001
            log.error("store check: %s not usable (%s): memory instead", root, exc)
    return MemoryRecords()


# ── the check ────────────────────────────────────────────────────────────────

class StoreCheck:
    def __init__(self, records: Any = None) -> None:
        self._records = records
        self._lock = threading.Lock()
        self.last_round: Dict[str, Any] = {}
        self.running = False

    @property
    def records(self):
        with self._lock:
            if self._records is None:
                self._records = records_from_env()
            return self._records

    def describe(self) -> str:
        return self.records.describe()

    # which files

    @staticmethod
    def known(store: Any, homes: Any) -> List[str]:
        keys: set = set()
        try:
            keys |= {_hex(d) for d in homes.digests()}
        except Exception as exc:  # noqa: BLE001 — said: the store's list may do
            log.warning("store check: the homes do not list (%s)", type(exc).__name__)
        for name in ("refs", "digests", "keys"):
            lister = getattr(store, name, None)
            if callable(lister):
                try:
                    keys |= {_hex(r) for r in lister()}
                except Exception:  # noqa: BLE001
                    pass
                break
        return sorted(k for k in keys if len(k) == 64)

    def due(self, keys: List[str], *, now: Optional[_dt.datetime] = None,
            days: Optional[float] = None) -> List[str]:
        now = now or _now()
        days = settings()["days"] if days is None else days
        seen = self.records.many(keys)
        fresh = now - _dt.timedelta(days=days)

        def order(key: str):
            entry = seen.get(key)
            when = _parse((entry or {}).get("checked_at"))
            return (0 if entry is None else 1, when or _dt.datetime.min.replace(
                tzinfo=_dt.timezone.utc), key)
        out = []
        for key in sorted(keys, key=order):
            entry = seen.get(key)
            when = _parse((entry or {}).get("checked_at"))
            if entry is not None and when is not None and when > fresh:
                continue
            out.append(key)
        return out

    # one file

    def verify(self, store: Any, key: str, *, mbps: Optional[float] = None,
               sleep: Callable[[float], None] = time.sleep,
               now: Optional[_dt.datetime] = None) -> Dict[str, Any]:
        """Rilegge i byte di un file e ne ricalcola l'impronta. → la voce."""
        ref = f"sha256:{key}"
        rate = (settings()["mbps"] if mbps is None else mbps) * 1024 * 1024
        started = time.monotonic()
        at = _iso(now or _now())
        entry: Dict[str, Any] = {"checked_at": at}
        old = self.records.get(key) or {}
        try:
            meta = store.head(ref)
            if meta is None:
                entry.update(ok=False, state="missing",
                             error="the store does not hold these bytes")
            else:
                size = int(meta.get("size") or 0)
                digest = hashlib.sha256()
                read = 0
                reader = getattr(store, "read_range", None)
                if reader is None:
                    data = store.get(ref) or b""
                    digest.update(data)
                    read = len(data)
                else:
                    while read < size:
                        part = reader(ref, read, min(PIECE, size - read))
                        if not part:
                            break
                        digest.update(part)
                        read += len(part)
                        # slow on purpose: never faster than the rate
                        due = read / rate - (time.monotonic() - started)
                        if due > 0:
                            sleep(due)
                found = digest.hexdigest()
                entry.update(size=size, read=read)
                if read != size:
                    entry.update(ok=False, state="short",
                                 error=f"read {read} bytes of {size}")
                elif found != key:
                    entry.update(ok=False, state="changed", found=found,
                                 error="the bytes no longer give their fingerprint")
                else:
                    entry.update(ok=True, state="ok", verified_at=at)
        except Exception as exc:  # noqa: BLE001 — said, file by file
            entry.update(ok=False, state="unread", error=f"{type(exc).__name__}: {exc}")
        if not entry.get("ok"):
            # the last time it was GOOD stays: that is the date a person needs
            if old.get("verified_at"):
                entry["verified_at"] = old["verified_at"]
            entry["failed_since"] = old.get("failed_since") or at
            log.error("store check: %s failed (%s): %s", ref, entry.get("state"),
                      entry.get("error"),
                      extra={"problem_key": f"store-check|{key}",
                             "problem_detail": {"ref": ref,
                                                "state": entry.get("state"),
                                                "size": entry.get("size"),
                                                "read": entry.get("read")}})
        elif old and not old.get("ok"):
            log.warning("store check: %s reads again", ref)
        entry["seconds"] = round(time.monotonic() - started, 3)
        self.records.put(key, entry)
        return entry

    # one round

    def run_once(self, store: Any, homes: Any, *, limit: Optional[int] = None,
                 max_seconds: Optional[float] = None, mbps: Optional[float] = None,
                 sleep: Callable[[float], None] = time.sleep,
                 now: Optional[_dt.datetime] = None) -> Dict[str, Any]:
        started = time.monotonic()
        at = _iso(now or _now())
        keys = self.known(store, homes)
        todo = self.due(keys, now=now)
        done = {"started_at": at, "known": len(keys), "due": len(todo),
                "checked": 0, "ok": 0, "failed": [], "bytes": 0}
        self.running = True
        try:
            for key in todo:
                if limit is not None and done["checked"] >= limit:
                    break
                if max_seconds is not None and time.monotonic() - started > max_seconds:
                    break
                entry = self.verify(store, key, mbps=mbps, sleep=sleep, now=now)
                done["checked"] += 1
                done["bytes"] += int(entry.get("read") or 0)
                if entry.get("ok"):
                    done["ok"] += 1
                else:
                    done["failed"].append({"ref": f"sha256:{key}",
                                           "state": entry.get("state")})
        finally:
            self.running = False
        done["seconds"] = round(time.monotonic() - started, 3)
        done["finished_at"] = _iso(_now())
        self.last_round = done
        if done["checked"]:
            log.info("store check: %d file(s) read again, %d good, %d failed, "
                     "%d bytes, %.1f s", done["checked"], done["ok"],
                     len(done["failed"]), done["bytes"], done["seconds"])
        return done

    # what a person reads

    def report(self, store: Any, homes: Any, *, failed_only: bool = False,
               limit: int = 200) -> Dict[str, Any]:
        keys = self.known(store, homes)
        seen = self.records.many(keys)
        never = [k for k in keys if k not in seen]
        good = [k for k in keys if (seen.get(k) or {}).get("ok")]
        bad = [k for k in keys if k in seen and not seen[k].get("ok")]
        oldest = min((seen[k].get("verified_at") for k in good
                      if seen[k].get("verified_at")), default=None)
        rows = []
        for key in (bad if failed_only else bad + sorted(
                good, key=lambda k: seen[k].get("verified_at") or "") + never):
            if len(rows) >= limit:
                break
            entry = seen.get(key) or {}
            rows.append({"ref": f"sha256:{key}", "state": entry.get("state", "never"),
                         "verified_at": entry.get("verified_at"),
                         "checked_at": entry.get("checked_at"),
                         "failed_since": entry.get("failed_since"),
                         "size": entry.get("size"), "error": entry.get("error")})
        return {"settings": settings(), "records": self.describe(),
                "running": self.running, "last_round": self.last_round,
                "totals": {"known": len(keys), "verified": len(good),
                           "failed": len(bad), "never": len(never)},
                "oldest_verified_at": oldest, "files": rows}

    def verified(self, refs: Iterable[str]) -> Dict[str, Dict[str, Any]]:
        """`ref` → {verified_at, state} for the refs that have a record."""
        keys = {_hex(r): r for r in refs}
        try:
            seen = self.records.many(list(keys))
        except Exception:  # noqa: BLE001 — a date is a note, not an answer
            return {}
        return {keys[k]: {"verified_at": v.get("verified_at"),
                          "checked_at": v.get("checked_at"),
                          "state": v.get("state")} for k, v in seen.items()}


CHECK = StoreCheck()


async def loop(get_store: Callable[[], Any], get_homes: Callable[[], Any]) -> None:
    """Il giro in sottofondo: mai in mezzo all'accensione, mai sul filo degli
    eventi (la lettura sta in un thread)."""
    await asyncio.sleep(settings()["start_seconds"])
    while True:
        if enabled():
            try:
                await asyncio.to_thread(
                    CHECK.run_once, get_store(), get_homes(),
                    max_seconds=settings()["every_minutes"] * 60 * 0.9)
            except Exception as exc:  # noqa: BLE001
                log.warning("store check: the round failed: %s", exc)
        await asyncio.sleep(settings()["every_minutes"] * 60)


# ── the routes (operators) ───────────────────────────────────────────────────

def mount(token_router: Any) -> None:
    def _main():
        from . import main as main_module
        return main_module

    def _homes():
        from . import asset_homes
        return asset_homes.ASSET_HOMES

    async def store_check_report(
            request: Request,
            failed_only: bool = Query(default=False, description="only the files "
                                      "whose bytes did not give their fingerprint"),
            limit: int = Query(default=200, ge=1, le=5000)) -> Dict[str, Any]:
        """**La verifica del deposito**: quando ogni file è stato verificato
        l'ultima volta (`verified_at`: i byte riletti davano la loro impronta),
        quali non la danno più (`failed`, con `failed_since`), quali non sono
        mai stati riletti, l'ultimo giro e le regolazioni. I guasti sono anche
        nel registro dei problemi (`GET /v1/admin/problems`)."""
        m = _main()
        m._require_operator(request)
        return await asyncio.to_thread(CHECK.report, m.ASSET_STORE, _homes(),
                                       failed_only=failed_only, limit=limit)

    async def store_check_run(
            request: Request,
            limit: int = Query(default=50, ge=1, le=10000,
                               description="at most this many files"),
            max_seconds: float = Query(default=60, gt=0, le=3600)) -> Dict[str, Any]:
        """Un giro adesso, con un tetto: gli stessi file, nello stesso ordine
        (mai verificati, poi i più vecchi), alla stessa velocità del giro in
        sottofondo."""
        m = _main()
        m._require_operator(request)
        if CHECK.running:
            from fastapi import HTTPException
            raise HTTPException(status_code=409, detail=(
                "a round of the store check is running: ask again when it ends"))
        return await asyncio.to_thread(CHECK.run_once, m.ASSET_STORE, _homes(),
                                       limit=limit, max_seconds=max_seconds)

    token_router.add_api_route(
        "/admin/store-check", store_check_report, methods=["GET"], tags=["node"],
        summary="When each file was last read again and found whole (operators)")
    token_router.add_api_route(
        "/admin/store-check/run", store_check_run, methods=["POST"], tags=["node"],
        responses={409: {"description": "a round is already running"}},
        summary="Read files of the store again now, within a bound (operators)")
