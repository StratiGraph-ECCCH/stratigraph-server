"""Who may read what, in the documents' database: `room_acl` and `asset_home`.

MICRO-DTC3 (E.D., 25 December 2026, decisions 3 and 6 of the first study and
§3 of the second). Two registers that take part in the gate leave their files
for Postgres, **behind the interfaces they already have**:

* the per-room ACL (`access.AclStore`: `get`, `put`, `delete`, `ids`) —
  until now one `<room>.acl.json` per room;
* the home of an asset (`asset_homes._Homes`: one record per digest) — until
  now one `asset-homes/<hh>/<hex>.json` per digest.

Nothing about the RULE changes: the same resolver reads the same documents. What
changes is where they sit, so there is one backup and the ACLs can be read
beside the documents they govern.

## Choosing, and going back

`EM_PERMISSIONS_STORE` says which archive answers:

* `postgres` — `room_acl` and `asset_home`, in the database of the documents
  (`EM_DOCUMENTS_*`). The default whenever those are set;
* `files` — the files of today (a directory beside the snapshots, or memory on a
  laptop). The default without Postgres, and **the way back**: set it and
  restart, and the process reads the files again.

The files are never deleted or rewritten by the move. Going back after the
switch therefore returns to the files *as they were when the move happened*:
whatever changed since lives in Postgres, and `python -m app.permissions_store
back` copies it into the files first (same copy, same verification, the other
direction). Said here and in the report, not discovered.

## The move: read, write, read again, compare

The first time a process opens the Postgres archive and finds its table EMPTY,
it copies the files in, **in one transaction**: every record is read from the
files, written, read back from the database and compared with what was read;
any difference — or any file that will not read — rolls the whole copy back and
the process stays on the files, saying why (`describe()`, `/v1/health`, the
log). A half-copied table never exists, so «empty» stays a safe test for «not
moved yet». `python -m app.permissions_store migrate --dry-run` says what it
would copy without writing.

## A read that fails grants nothing

As today: the ACL store RAISES on a read it cannot complete (a room whose ACL
will not read is refused, never «no access list»); the homes store answers
«no home known», and the gate falls back to the graph and the door, never to
«anybody».
"""

from __future__ import annotations

import json
import logging
import os
import threading
from typing import Any, Callable, Dict, List, Optional, Tuple

log = logging.getLogger("stratigraph.permissions")

POSTGRES = "postgres"
FILES = "files"
ENV = "EM_PERMISSIONS_STORE"

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS room_acl (
    room_id    text  PRIMARY KEY,
    acl        jsonb NOT NULL,
    written_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS asset_home (
    digest     text  PRIMARY KEY CHECK (digest ~ '^[0-9a-f]{64}$'),
    entry      jsonb NOT NULL,
    written_at timestamptz NOT NULL DEFAULT now()
);
"""


def backend(environ: Optional[Dict[str, str]] = None) -> str:
    """`postgres` or `files`, from `EM_PERMISSIONS_STORE` and `EM_DOCUMENTS_*`.

    An unknown word is refused rather than guessed: an operator who wrote
    `postgress` meant something, and «files» is not obviously it."""
    env = environ if environ is not None else os.environ
    said = (env.get(ENV) or "").strip().lower()
    from . import documents as docs

    has_pg = bool(docs.dsn_from_env(env))
    if not said:
        return POSTGRES if has_pg else FILES
    if said in (FILES, "file", "directory", "dir"):
        return FILES
    if said in (POSTGRES, "postgresql", "pg"):
        if not has_pg:
            raise RuntimeError(
                f"{ENV}=postgres, but EM_DOCUMENTS_* is not set: there is no "
                f"database to keep the permissions in. Set both, or neither.")
        return POSTGRES
    raise RuntimeError(f"{ENV}={said!r}: expected 'postgres' or 'files'")


# ── one pool per database, shared by the registers of this module ───────────

_POOLS: Dict[str, Any] = {}
_POOLS_LOCK = threading.Lock()


def pool_for(environ: Optional[Dict[str, str]] = None) -> Any:
    """The pool of the documents' database: the snapshot store's when it has
    already opened one for the same DSN, else one opened here, once."""
    env = environ if environ is not None else os.environ
    from . import documents as docs

    dsn = docs.dsn_from_env(env)
    if not dsn:
        raise RuntimeError("no EM_DOCUMENTS_* — no database for the permissions")
    with _POOLS_LOCK:
        if dsn in _POOLS:
            return _POOLS[dsn]
        pool = None
        try:
            import sys
            ws = sys.modules.get("app.ws")
            store = getattr(ws, "SNAPSHOT_STORE", None) if ws else None
            if getattr(store, "dsn", None) == dsn:
                pool = store.pool
        except Exception:  # noqa: BLE001 — no store to share: our own pool
            pool = None
        if pool is None:
            pool = docs.open_pool(dsn, min_size=1, max_size=4)
        _POOLS[dsn] = pool
        return pool


def ensure_schema(pool: Any) -> None:
    with pool.connection() as conn:
        conn.execute(SCHEMA_SQL)
        conn.commit()


# ── the move ─────────────────────────────────────────────────────────────────

class MoveRefused(RuntimeError):
    """The copy did not come back identical, or a file would not read."""


def _acl_records(files: Any) -> List[Tuple[str, Dict[str, Any]]]:
    """Every ACL the files hold, `(room, acl)`. A file that will not read
    RAISES: an ACL left behind is a grant silently dropped."""
    lister = getattr(files, "ids", None)
    if lister is None:
        return []
    out = []
    for room in lister():
        acl = files.get(room)
        if acl is None:
            continue
        if not isinstance(acl, dict):
            raise MoveRefused(f"the ACL of {room!r} is not an object")
        out.append((room, acl))
    return out


def _home_records(files: Any) -> Tuple[List[Tuple[str, Dict[str, Any]]], List[str]]:
    """Every home record, `(hex, entry)`, and the keys whose file would not
    read. Those are reported and NOT copied: the directory itself already reads
    them as «no home known», and copying an empty record would only hide them."""
    out, unread = [], []
    for key in files._keys():
        entry = files._load(key)
        if not entry:
            unread.append(key)
            continue
        out.append((key, entry))
    return out, unread


def move_into_postgres(kind: str, files: Any, pool: Any, *,
                       dry_run: bool = False, only_if_empty: bool = True
                       ) -> Dict[str, Any]:
    """Copy one register from its files into its table, in ONE transaction.

    → `{kind, copied, unread, skipped, dry_run}`. Raises `MoveRefused` (and
    writes nothing) when a record does not come back identical. `only_if_empty`
    leaves a table that already has rows alone (`skipped: "not empty"`).
    """
    if kind == "acl":
        table, key_col, val_col = "room_acl", "room_id", "acl"
        records, unread = _acl_records(files), []
        from .access import safe_room_key as norm
    elif kind == "homes":
        table, key_col, val_col = "asset_home", "digest", "entry"
        records, unread = _home_records(files)
        norm = lambda k: k  # noqa: E731
    else:
        raise ValueError(kind)
    result = {"kind": kind, "copied": 0, "unread": unread, "skipped": None,
              "dry_run": dry_run, "records": len(records)}
    ensure_schema(pool)
    with pool.connection() as conn:
        try:
            existing = conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            if only_if_empty and existing:
                result["skipped"] = "not empty"
                conn.rollback()
                return result
            if dry_run:
                conn.rollback()
                return result
            for key, value in records:
                conn.execute(
                    f"INSERT INTO {table} ({key_col}, {val_col}) VALUES (%s, %s::jsonb) "
                    f"ON CONFLICT ({key_col}) DO UPDATE SET {val_col} = EXCLUDED.{val_col}, "
                    f"written_at = now()",
                    (norm(key), json.dumps(value, ensure_ascii=False)))
            # READ BACK, inside the same transaction, and compare
            back = dict(conn.execute(f"SELECT {key_col}, {val_col} FROM {table}").fetchall())
            for key, value in records:
                got = back.get(norm(key))
                if got != json.loads(json.dumps(value, ensure_ascii=False)):
                    raise MoveRefused(
                        f"{kind}: {key!r} did not come back identical from {table}")
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
    result["copied"] = len(records)
    return result


def move_back_to_files(kind: str, pg_store: Any, files: Any) -> Dict[str, Any]:
    """The other direction, for the way back: every Postgres record into the
    files, then each file read again and compared. Files are overwritten only
    for the records Postgres holds; nothing is deleted."""
    copied = 0
    if kind == "acl":
        for room in pg_store.ids():
            acl = pg_store.get(room)
            if acl is None:
                continue
            files.put(room, acl)
            if files.get(room) != acl:
                raise MoveRefused(f"acl: {room!r} did not come back identical from the files")
            copied += 1
    elif kind == "homes":
        for key in pg_store._keys():
            entry = pg_store._load(key)
            if not entry:
                continue
            files._save(key, entry)
            if files._load(key) != entry:
                raise MoveRefused(f"homes: {key!r} did not come back identical from the files")
            copied += 1
    else:
        raise ValueError(kind)
    return {"kind": kind, "copied": copied}


# ── what a process chooses at start ──────────────────────────────────────────

#: kind → the sentence `describe()` adds when the move was refused and the
#: process stayed on the files. Empty when nothing went wrong.
FELL_BACK: Dict[str, str] = {}


def choose(kind: str, files: Any, make_pg: Callable[[Any], Any],
           environ: Optional[Dict[str, str]] = None) -> Any:
    """The archive this process uses for `kind`.

    `files` is the archive of today (built by the caller), `make_pg(pool)` the
    Postgres one. With `postgres` chosen, an empty table is filled from the
    files first; a refused move leaves the process ON THE FILES, logged and
    said by `describe()` — the files are the complete, older truth, and a
    half-filled table is never used.
    """
    FELL_BACK.pop(kind, None)
    if backend(environ) != POSTGRES:
        return files
    pool = pool_for(environ)
    pg = make_pg(pool)
    if type(files).__name__.startswith("InMemory"):
        return pg                      # nothing on disk to bring along
    try:
        done = move_into_postgres(kind, files, pool)
    except Exception as exc:  # noqa: BLE001 — said, and the files keep answering
        reason = f"{type(exc).__name__}: {exc}"
        FELL_BACK[kind] = reason
        log.error("permissions: %s stays on the files — the move into Postgres "
                  "was refused (%s)", kind, reason)
        return files
    if done.get("copied"):
        log.warning("permissions: %s moved into Postgres — %d records copied and "
                    "read back identical; the files stay where they are",
                    kind, done["copied"])
    if done.get("unread"):
        log.warning("permissions: %s — %d files would not read and were not "
                    "copied (they read as «no home known» in the files too): %s",
                    kind, len(done["unread"]), ", ".join(done["unread"][:5]))
    return pg


# ── the command line ─────────────────────────────────────────────────────────

def _files_for(kind: str, env: Dict[str, str]) -> Any:
    if kind == "acl":
        from .access import files_acl_store_from_env
        return files_acl_store_from_env(env)
    from .asset_homes import files_homes_from_env
    return files_homes_from_env(env)


def _pg_for(kind: str, pool: Any) -> Any:
    if kind == "acl":
        from .access import PostgresAclStore
        return PostgresAclStore(pool)
    from .asset_homes import PostgresAssetHomes
    return PostgresAssetHomes(pool)


def _main(argv: List[str]) -> int:
    import argparse

    p = argparse.ArgumentParser(
        prog="python -m app.permissions_store",
        description="room_acl and asset_home: from the files into Postgres, "
                    "or back (MICRO-DTC3).")
    p.add_argument("action", choices=["migrate", "back", "verify"])
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--kind", choices=["acl", "homes", "both"], default="both")
    args = p.parse_args(argv)
    env = dict(os.environ)
    # THE COMMAND LINE NEVER MOVES ANYTHING BY IMPORTING (MICRO-DTC7, measured
    # in the rehearsal on a copy of the dev node's files): `asset_homes` and
    # `ws` build their archives when they are imported, and with
    # `EM_PERMISSIONS_STORE=postgres` that build IS the move. `migrate
    # --dry-run` then copied the 8 146 homes before saying what it «would»
    # copy. The archives this command reads are built below, explicitly: the
    # process's own default is pinned to the files first.
    os.environ[ENV] = FILES
    from . import documents as docs
    dsn = docs.dsn_from_env(env)
    if not dsn:
        print("EM_DOCUMENTS_* is not set: there is no database to move into.")
        return 2
    pool = docs.open_pool(dsn)
    try:
        return _run(args, env, pool)
    finally:
        # closed by us, not by the interpreter at shutdown (where psycopg_pool
        # can no longer join its threads, and says so after the last line)
        pool.close()


def _run(args: Any, env: Dict[str, str], pool: Any) -> int:
    kinds = ["acl", "homes"] if args.kind == "both" else [args.kind]
    code = 0
    for kind in kinds:
        files = _files_for(kind, env)
        if type(files).__name__.startswith("InMemory"):
            print(f"{kind}: no directory configured (EM_SNAPSHOT_DIR / EM_ACL_DIR / "
                  f"EM_ASSET_HOMES_DIR) — nothing to move")
            continue
        pg = _pg_for(kind, pool)
        if args.action == "migrate":
            print(json.dumps(move_into_postgres(kind, files, pool, dry_run=args.dry_run)))
        elif args.action == "back":
            if args.dry_run:
                n = len(pg.ids()) if kind == "acl" else len(pg._keys())
                print(json.dumps({"kind": kind, "would_copy": n}))
            else:
                print(json.dumps(move_back_to_files(kind, pg, files)))
        else:
            diff = verify(kind, files, pg)
            print(json.dumps(diff))
            code = code or (1 if diff["differ"] or diff["only_files"]
                            or diff["only_postgres"] else 0)
    return code


def verify(kind: str, files: Any, pg: Any) -> Dict[str, Any]:
    """The two archives side by side: which keys differ, which are only on one
    side. Reads only."""
    if kind == "acl":
        from .access import safe_room_key
        left = {safe_room_key(k): v for k, v in _acl_records(files)}
        right = {k: pg.get(k) for k in pg.ids()}
    else:
        left = dict(_home_records(files)[0])
        right = {k: pg._load(k) for k in pg._keys()}
    return {"kind": kind,
            "only_files": sorted(set(left) - set(right)),
            "only_postgres": sorted(set(right) - set(left)),
            "differ": sorted(k for k in set(left) & set(right) if left[k] != right[k])}


if __name__ == "__main__":  # pragma: no cover
    import sys
    raise SystemExit(_main(sys.argv[1:]))
