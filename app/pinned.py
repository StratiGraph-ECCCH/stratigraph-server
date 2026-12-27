"""LE VERSIONI FISSATE DI UNA STANZA (MICRO-LF2, E.D. 26 dic 2026, 11:24–11:52).

Una persona che può scrivere nella stanza **fissa** lo stato di adesso con un
nome (obbligatorio), una nota, chi e quando. La versione si elenca, si apre in
sola lettura, si ripristina come revisione nuova; la elimina solo chi gestisce
la stanza (o l'operatore del nodo).

## Lo stesso stato di `pin_version`, non un secondo meccanismo

L'identità di una versione fissata è quella di `s3dgraphy.container.pin_version`:
`content_digest` del documento — `sha256:<12 hex>` sui grafi e sul grafo attivo,
non sulla disposizione, non sulla presentazione, non sul blocco della versione.
Due fissazioni dello stesso contenuto sono **la stessa** versione fissata (lo dice
la docstring di `pin_version`, e qui vale: la seconda risponde con la prima).

**[scelta] Si tengono i byte della stanza, non il documento ricostruito.**
`pin_version` restituisce `build_container(parse_container(doc))`, e il giro di
andata e ritorno non è neutro sui documenti veri: misurato sulle 171 stanze del
nodo di sviluppo (copie in `/tmp/dtc8/docs`), 162 cambiano contenuto
(etichette, descrizioni, perfino id di nodi). Fissare quello avrebbe voluto dire
fissare un documento che la stanza non ha mai avuto. Quindi: stessa funzione
d'identità (`content_digest`), applicata ai byte che la stanza ha; il blocco
`version` è quello che il documento porta, non uno nuovo.

## Dove stanno

Postgres (`room_pins`, nel database dei documenti, con il suo pool) quando i
documenti stanno lì; altrimenti una cartella (`EM_PINS_DIR`, o
`<EM_SNAPSHOT_DIR>/pins`); altrimenti la memoria, e `describe()` lo dice.

## I file protetti (punto 2)

Una versione fissata protegge **sempre** i file che cita (`citing`). Le
revisioni automatiche della stanza li proteggono per `EM_REVISION_PROTECT_DAYS`
giorni (90 se non detto) dalla loro scrittura (`history_citations`): solo uno
store che tiene la storia (Postgres) ne ha; gli altri hanno soltanto la
revisione corrente, che il cestino già chiedeva.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import logging
import os
import pathlib
import threading
from typing import Any, Dict, Iterable, List, Optional, Tuple

log = logging.getLogger("stratigraph.pins")

ENV_DIR = "EM_PINS_DIR"
ENV_PROTECT_DAYS = "EM_REVISION_PROTECT_DAYS"
DEFAULT_PROTECT_DAYS = 90
NAME_MAX = 200
NOTE_MAX = 4000

TABLE = "room_pins"
SCHEMA_SQL = f"""
CREATE TABLE IF NOT EXISTS {TABLE} (
    room_id    text        NOT NULL,
    pin_id     text        NOT NULL,
    record     jsonb       NOT NULL,
    digests    text[]      NOT NULL DEFAULT '{{}}',
    raw        bytea       NOT NULL,
    written_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (room_id, pin_id)
);
CREATE INDEX IF NOT EXISTS {TABLE}_digests ON {TABLE} USING gin (digests);
"""


def protect_days(environ: Optional[Dict[str, str]] = None) -> int:
    """Per quanti giorni una revisione automatica protegge i file che cita."""
    env = environ if environ is not None else os.environ
    try:
        return max(0, int(str(env.get(ENV_PROTECT_DAYS, DEFAULT_PROTECT_DAYS)).strip()))
    except ValueError:
        return DEFAULT_PROTECT_DAYS


def now_iso() -> str:
    return (_dt.datetime.now(_dt.timezone.utc).replace(microsecond=0)
            .isoformat().replace("+00:00", "Z"))


def serialise(document: Dict[str, Any]) -> bytes:
    """I byte che uno store scrive per questo documento (la stessa chiamata di
    `PostgresSnapshotStore.put`): la versione fissata e la revisione che il
    ripristino scriverà hanno la stessa impronta."""
    return json.dumps(document, ensure_ascii=False, indent=1).encode("utf-8")


def identity(document: Dict[str, Any]) -> str:
    """L'identità di `pin_version`: `content_digest` del documento."""
    from s3dgraphy.container import content_digest
    return content_digest(document)


def digests_in(document: Any) -> List[str]:
    """Ogni `sha256:<hex>` che i nodi del documento citano (`data.checksum`),
    con la stessa lettura del cestino (`main._digests_in`)."""
    from .assets import asset_ref_valid
    found: set = set()
    if not isinstance(document, dict):
        return []
    graphs = document.get("graphs")
    sections = list(graphs.values()) if isinstance(graphs, dict) else [document]
    for section in sections:
        if not isinstance(section, dict):
            continue
        for node in section.get("nodes") or []:
            data = node.get("data") if isinstance(node, dict) else None
            ref = str((data or {}).get("checksum") or "")
            if asset_ref_valid(ref):
                found.add(ref.lower())
    return sorted(found)


def study_embargo(document: Any) -> Optional[str]:
    """L'embargo dello studio di un documento, letto come lo legge la porta
    della stanza (`Room.embargo`): `header.embargo`, poi la libreria. Un
    documento che non si legge non dichiara niente (come là)."""
    if not isinstance(document, dict):
        return None
    header = document.get("header") or {}
    declared = header.get("embargo") or header.get("embargo_until") \
        if isinstance(header, dict) else None
    if declared:
        return str(declared)
    try:
        from s3dgraphy.study import study_metadata
        return study_metadata(document).get("embargo")
    except Exception:  # noqa: BLE001
        return None


def make_record(room_id: str, document: Dict[str, Any], *, name: str, note: str,
                by: Optional[str], at: str, revision: Optional[int]
                ) -> Tuple[Dict[str, Any], bytes]:
    raw = serialise(document)
    digests = digests_in(document)
    version = document.get("version") if isinstance(document.get("version"), dict) else None
    record = {
        "room": room_id, "id": identity(document), "name": name, "note": note,
        "pinned_by": by, "pinned_at": at, "revision": revision,
        "version": version, "sha256": hashlib.sha256(raw).hexdigest(),
        "bytes": len(raw), "files": len(digests), "digests": digests,
    }
    return record, raw


def public(record: Dict[str, Any], *, with_digests: bool = False) -> Dict[str, Any]:
    out = {k: v for k, v in record.items() if k != "digests"}
    if with_digests:
        out["digests"] = list(record.get("digests") or [])
    return out


# ══════════════════════════════════════════════════════════════════════════
# the stores
# ══════════════════════════════════════════════════════════════════════════

class InMemoryPins:
    durable = False

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._data: Dict[str, Dict[str, Tuple[Dict[str, Any], bytes]]] = {}

    def describe(self) -> str:
        return "memory (not durable — dies with the process)"

    def put(self, record: Dict[str, Any], raw: bytes) -> Tuple[Dict[str, Any], bool]:
        with self._lock:
            mine = self._data.setdefault(record["room"], {})
            if record["id"] in mine:
                return dict(mine[record["id"]][0]), False
            mine[record["id"]] = (json.loads(json.dumps(record)), bytes(raw))
            return dict(record), True

    def list(self, room_id: str) -> List[Dict[str, Any]]:
        with self._lock:
            rows = [dict(r) for r, _ in (self._data.get(room_id) or {}).values()]
        return sorted(rows, key=lambda r: r.get("pinned_at") or "", reverse=True)

    def get(self, room_id: str, pin_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            found = (self._data.get(room_id) or {}).get(pin_id)
        return dict(found[0]) if found else None

    def raw(self, room_id: str, pin_id: str) -> Optional[bytes]:
        with self._lock:
            found = (self._data.get(room_id) or {}).get(pin_id)
        return bytes(found[1]) if found else None

    def delete(self, room_id: str, pin_id: str) -> bool:
        with self._lock:
            mine = self._data.get(room_id) or {}
            return mine.pop(pin_id, None) is not None

    def forget_room(self, room_id: str) -> int:
        with self._lock:
            return len(self._data.pop(room_id, None) or {})

    def citing(self, refs: Optional[Iterable[str]] = None
               ) -> Dict[str, List[Dict[str, Any]]]:
        wanted = {str(r).lower() for r in refs} if refs is not None else None
        out: Dict[str, List[Dict[str, Any]]] = {}
        with self._lock:
            rows = [r for mine in self._data.values() for r, _ in mine.values()]
        for record in rows:
            for ref in record.get("digests") or []:
                if wanted is None or ref in wanted:
                    out.setdefault(ref, []).append(_who(record))
        return out


def _who(record: Dict[str, Any]) -> Dict[str, Any]:
    return {"room": record.get("room"), "id": record.get("id"),
            "name": record.get("name"), "pinned_at": record.get("pinned_at"),
            "pinned_by": record.get("pinned_by")}


class DirectoryPins(InMemoryPins):
    """`<root>/<room>/<id>.json` (il record) e `<id>.em.json` (i byte), scritti
    con un file temporaneo e una rinomina."""

    durable = True

    def __init__(self, root: os.PathLike) -> None:
        super().__init__()
        self.root = pathlib.Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def describe(self) -> str:
        return f"directory ({self.root})"

    @staticmethod
    def _safe(text: str) -> str:
        return "".join(c if c.isalnum() or c in "-_." else "_" for c in text)

    def _dir(self, room_id: str) -> pathlib.Path:
        return self.root / self._safe(room_id)

    def _paths(self, room_id: str, pin_id: str) -> Tuple[pathlib.Path, pathlib.Path]:
        base = self._dir(room_id) / self._safe(pin_id)
        return base.with_suffix(".json"), base.with_suffix(".em.json")

    @staticmethod
    def _write(path: pathlib.Path, blob: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_bytes(blob)
        tmp.replace(path)

    def put(self, record, raw):
        meta, body = self._paths(record["room"], record["id"])
        with self._lock:
            if meta.is_file():
                return json.loads(meta.read_text(encoding="utf-8")), False
            self._write(body, bytes(raw))
            self._write(meta, json.dumps(record, ensure_ascii=False, indent=1)
                        .encode("utf-8"))
        return dict(record), True

    def _records(self, room_id: Optional[str] = None) -> List[Dict[str, Any]]:
        dirs = [self._dir(room_id)] if room_id is not None else \
            [p for p in self.root.iterdir() if p.is_dir()]
        out = []
        for folder in dirs:
            if not folder.is_dir():
                continue
            for meta in folder.glob("*.json"):
                if meta.name.endswith(".em.json"):
                    continue
                out.append(json.loads(meta.read_text(encoding="utf-8")))
        return out

    def list(self, room_id):
        with self._lock:
            rows = self._records(room_id)
        return sorted(rows, key=lambda r: r.get("pinned_at") or "", reverse=True)

    def get(self, room_id, pin_id):
        meta, _ = self._paths(room_id, pin_id)
        with self._lock:
            return json.loads(meta.read_text(encoding="utf-8")) if meta.is_file() else None

    def raw(self, room_id, pin_id):
        _, body = self._paths(room_id, pin_id)
        with self._lock:
            return body.read_bytes() if body.is_file() else None

    def delete(self, room_id, pin_id):
        meta, body = self._paths(room_id, pin_id)
        with self._lock:
            had = meta.is_file()
            meta.unlink(missing_ok=True)
            body.unlink(missing_ok=True)
        return had

    def forget_room(self, room_id):
        folder = self._dir(room_id)
        with self._lock:
            if not folder.is_dir():
                return 0
            n = 0
            for path in folder.iterdir():
                if path.name.endswith(".json") and not path.name.endswith(".em.json"):
                    n += 1
                path.unlink(missing_ok=True)
            folder.rmdir()
        return n

    def citing(self, refs=None):
        wanted = {str(r).lower() for r in refs} if refs is not None else None
        with self._lock:
            rows = self._records()
        out: Dict[str, List[Dict[str, Any]]] = {}
        for record in rows:
            for ref in record.get("digests") or []:
                if wanted is None or ref in wanted:
                    out.setdefault(ref, []).append(_who(record))
        return out


class PostgresPins:
    durable = True

    def __init__(self, pool: Any) -> None:
        self._pool = pool
        with pool.connection() as conn:
            conn.execute(SCHEMA_SQL)
            conn.commit()

    def describe(self) -> str:
        return f"postgres ({TABLE})"

    def put(self, record, raw):
        from psycopg.types.json import Jsonb  # type: ignore
        with self._pool.connection() as conn:
            row = conn.execute(
                f"INSERT INTO {TABLE} (room_id, pin_id, record, digests, raw) "
                f"VALUES (%s, %s, %s, %s, %s) ON CONFLICT (room_id, pin_id) "
                f"DO NOTHING RETURNING pin_id",
                (record["room"], record["id"], Jsonb(record),
                 list(record.get("digests") or []), bytes(raw))).fetchone()
            conn.commit()
            if row is not None:
                return dict(record), True
            old = conn.execute(
                f"SELECT record FROM {TABLE} WHERE room_id = %s AND pin_id = %s",
                (record["room"], record["id"])).fetchone()
        return dict(old[0]) if old else dict(record), False

    def list(self, room_id):
        with self._pool.connection() as conn:
            rows = conn.execute(f"SELECT record FROM {TABLE} WHERE room_id = %s",
                                (room_id,)).fetchall()
        return sorted((dict(r[0]) for r in rows),
                      key=lambda r: r.get("pinned_at") or "", reverse=True)

    def get(self, room_id, pin_id):
        with self._pool.connection() as conn:
            row = conn.execute(
                f"SELECT record FROM {TABLE} WHERE room_id = %s AND pin_id = %s",
                (room_id, pin_id)).fetchone()
        return dict(row[0]) if row else None

    def raw(self, room_id, pin_id):
        with self._pool.connection() as conn:
            row = conn.execute(
                f"SELECT raw FROM {TABLE} WHERE room_id = %s AND pin_id = %s",
                (room_id, pin_id)).fetchone()
        return bytes(row[0]) if row else None

    def delete(self, room_id, pin_id):
        with self._pool.connection() as conn:
            n = conn.execute(f"DELETE FROM {TABLE} WHERE room_id = %s AND pin_id = %s",
                             (room_id, pin_id)).rowcount
            conn.commit()
        return bool(n)

    def forget_room(self, room_id):
        with self._pool.connection() as conn:
            n = conn.execute(f"DELETE FROM {TABLE} WHERE room_id = %s",
                             (room_id,)).rowcount
            conn.commit()
        return int(n or 0)

    def citing(self, refs=None):
        sql = f"SELECT record FROM {TABLE}"
        args: Tuple[Any, ...] = ()
        wanted = None
        if refs is not None:
            wanted = sorted({str(r).lower() for r in refs})
            if not wanted:
                return {}
            sql += " WHERE digests && %s"
            args = (wanted,)
        with self._pool.connection() as conn:
            rows = conn.execute(sql, args).fetchall()
        out: Dict[str, List[Dict[str, Any]]] = {}
        keep = set(wanted) if wanted is not None else None
        for (record,) in rows:
            for ref in record.get("digests") or []:
                if keep is None or ref in keep:
                    out.setdefault(ref, []).append(_who(record))
        return out


def pins_from_env(environ: Optional[Dict[str, str]] = None):
    env = environ if environ is not None else os.environ
    from . import documents as docs
    if docs.dsn_from_env(env):
        try:
            from .permissions_store import pool_for
            return PostgresPins(pool_for(env))
        except Exception as exc:  # noqa: BLE001 — said, and a directory instead
            log.error("pinned versions: Postgres not usable (%s): a directory or "
                      "memory instead", type(exc).__name__)
    root = env.get(ENV_DIR)
    if not root and env.get("EM_SNAPSHOT_DIR"):
        root = str(pathlib.Path(env["EM_SNAPSHOT_DIR"]) / "pins")
    if root:
        try:
            return DirectoryPins(root)
        except Exception as exc:  # noqa: BLE001
            log.error("pinned versions: %s not usable (%s): memory instead", root, exc)
    return InMemoryPins()


_PINS: Any = None
_PINS_LOCK = threading.Lock()


def pins():
    """Il registro di questo processo, aperto alla prima domanda (non
    all'import: il pool dei documenti nasce con lo store). Le prove lo
    sostituiscono con `set_pins`."""
    global _PINS
    with _PINS_LOCK:
        if _PINS is None:
            _PINS = pins_from_env()
        return _PINS


def set_pins(store: Any) -> Any:
    global _PINS
    with _PINS_LOCK:
        old, _PINS = _PINS, store
    return old


# ══════════════════════════════════════════════════════════════════════════
# what the automatic revisions cite, inside the window
# ══════════════════════════════════════════════════════════════════════════

_HISTORY_SQL = """
SELECT d.project_id, d.revision, d.written_at, t.c
  FROM {table} d,
       LATERAL (SELECT lower(jsonb_path_query(d.doc,
                 'lax $.graphs.*.nodes[*].data.checksum') #>> '{{}}') AS c) t
 WHERE d.written_at > now() - make_interval(days => %s)
   AND t.c LIKE 'sha256:%%'
"""


def history_citations(store: Any, refs: Optional[Iterable[str]] = None, *,
                      days: Optional[int] = None, per_ref: int = 5
                      ) -> Dict[str, List[Dict[str, Any]]]:
    """`ref` → le revisioni automatiche (stanza, numero, scritta il, protegge
    fino al) scritte negli ultimi `days` giorni che lo citano — le più recenti
    prima, al più `per_ref` per file (la frase ne nomina poche; il conto è
    `count`).

    Solo uno store con la storia (Postgres: `revisions` e `raw_at`) ne ha. Gli
    altri tengono la revisione corrente soltanto, che il cestino già chiede:
    qui rispondono vuoto. Una lettura che non riesce **alza**: chi chiede
    decide di chiudere (fail closed), non di dire «nessuno»."""
    days = protect_days() if days is None else int(days)
    if days <= 0:
        return {}
    pool = getattr(store, "pool", None)
    table = getattr(getattr(store, "_docs", None), "TABLE", None)
    if pool is None or table is None or not callable(getattr(store, "revisions", None)):
        return {}
    sql = _HISTORY_SQL.format(table=table)
    args: List[Any] = [days]
    wanted = None
    if refs is not None:
        wanted = sorted({str(r).lower() for r in refs})
        if not wanted:
            return {}
        sql += " AND t.c = ANY(%s)"
        args.append(wanted)
    sql += " ORDER BY d.written_at DESC"
    with pool.connection() as conn:
        rows = conn.execute(sql, tuple(args)).fetchall()
    out: Dict[str, List[Dict[str, Any]]] = {}
    seen: set = set()
    for room, revision, written_at, ref in rows:
        key = (ref, room, revision)
        if key in seen:
            continue
        seen.add(key)
        mine = out.setdefault(ref, [])
        if len(mine) < per_ref:
            when = written_at if isinstance(written_at, _dt.datetime) else None
            until = (when + _dt.timedelta(days=days)) if when else None
            mine.append({"room": room, "revision": int(revision),
                         "written_at": _iso(when), "until": _iso(until)})
        else:
            mine[-1]["more"] = mine[-1].get("more", 0) + 1
    return out


def _iso(when: Optional[_dt.datetime]) -> Optional[str]:
    if when is None:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=_dt.timezone.utc)
    return when.astimezone(_dt.timezone.utc).replace(microsecond=0) \
        .isoformat().replace("+00:00", "Z")


def protection_sentence(who: Dict[str, Any]) -> str:
    """La frase che legge chi è bloccato: QUALE versione protegge il file."""
    parts: List[str] = []
    for pin in (who.get("pins") or [])[:5]:
        parts.append(f"the version «{pin.get('name')}» pinned in room "
                     f"{pin.get('room')} on {pin.get('pinned_at')} ({pin.get('id')}), "
                     f"which protects its files for as long as it is kept")
    more = len(who.get("pins") or []) - 5
    if more > 0:
        parts.append(f"{more} more pinned version(s)")
    for rev in (who.get("revisions") or [])[:3]:
        parts.append(f"revision {rev.get('revision')} of room {rev.get('room')}, "
                     f"written {rev.get('written_at')}, which protects its files "
                     f"until {rev.get('until')}")
    if who.get("history_unread"):
        parts.append("the room histories, which did not read (in doubt, protected)")
    if who.get("pins_unread"):
        parts.append("the pinned versions, which did not read (in doubt, protected)")
    return "; ".join(parts)
