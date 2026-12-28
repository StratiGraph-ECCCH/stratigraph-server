"""Big uploads: bytes that arrive as a stream, and uploads that survive a cut.

U1 (MICRO-LA-BARRA-E-LE-STANZE, 3 October 2026). E.D. decided that **everything
goes up to the asset storage, raw photographs included** — it is also the
safety copy. Measured the same day: `PUT /v1/rooms/{id}/asset` did
`await request.body()`, so a 2 GB file was a 2 GB `bytes` inside the server
(twice, briefly, while the store copied it), and a connection that dropped at
1.9 GB started again from zero. Fine for a document; not for hundreds of GB of
photogrammetry.

Two things, both transport, no logic about graphs (same rule as `assets.py`):

* **`receive_stream`** — the body is read chunk by chunk into a file on disk,
  hashing as it goes, and the file is handed to the store with `put_file`. The
  server holds one chunk (≈64 KiB from uvicorn) at a time.
* **`UploadSessions`** — a resumable upload: declare the size, send pieces with
  their offset, ask where you are after a cut, and when the last byte lands the
  file is verified (sha256) and stored. The partial file IS the state: its
  length is the offset, so there is nothing to keep in step with it, and a
  restart of the server finds every session where it was left.

**Where the partial bytes live.** `EM_UPLOAD_DIR`; failing that beside the
snapshots (`<EM_SNAPSHOT_DIR>/uploads-in-progress`), the convention every other
durable record here follows; failing that the system temp directory — which
survives a restart of the process but not of the machine, and `describe()`
says so.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import pathlib
import re
import tempfile
import threading
import uuid
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple

#: `sha256:<hex>` or `<hex>` → `<hex>`; anything else is not a digest
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_UPLOAD_ID = re.compile(r"^[0-9a-f]{32}$")


def normalise_sha256(value: Any) -> Optional[str]:
    """The bare lower-case hex of a sha256 written either way, or None."""
    if value in (None, ""):
        return None
    text = str(value).strip().lower()
    if text.startswith("sha256:"):
        text = text[len("sha256:"):]
    return text if _HEX64.match(text) else None


def upload_dir_from_env(environ: Optional[Dict[str, str]] = None) -> pathlib.Path:
    env = environ if environ is not None else os.environ
    root = env.get("EM_UPLOAD_DIR")
    if not root and env.get("EM_SNAPSHOT_DIR"):
        root = str(pathlib.Path(env["EM_SNAPSHOT_DIR"]) / "uploads-in-progress")
    if not root:
        root = str(pathlib.Path(tempfile.gettempdir()) / "em-uploads")
    path = pathlib.Path(root)
    path.mkdir(parents=True, exist_ok=True)
    return path


async def receive_stream(chunks: AsyncIterator[bytes], target: pathlib.Path, *,
                         append: bool = False, hasher: Any = None,
                         limit: Optional[int] = None) -> Tuple[int, bool]:
    """Write an async stream of chunks to `target`; return `(written, over)`.

    `over` is True when the stream went past `limit` bytes: the writing stops
    at the limit (nothing past it touches the disk) and the caller refuses.
    The file is flushed chunk by chunk and closed in a `finally`, so when the
    client goes away in the middle (`ClientDisconnect`, raised out of the
    stream) every byte that DID arrive is on disk — which is what makes the
    offset after a cut the true one.
    """
    written = 0
    over = False
    with open(target, "ab" if append else "wb") as fh:
        try:
            async for chunk in chunks:
                if not chunk:
                    continue
                if limit is not None and written + len(chunk) > limit:
                    chunk = chunk[:max(0, limit - written)]
                    over = True
                if chunk:
                    fh.write(chunk)
                    if hasher is not None:
                        hasher.update(chunk)
                    written += len(chunk)
                if over:
                    break
        finally:
            fh.flush()
    return written, over


def sha256_of_file(path: pathlib.Path, block: int = 1024 * 1024) -> str:
    """The digest of a file read a megabyte at a time — the completion check of
    a resumable upload, whose hash cannot be carried across a restart (hashlib's
    state does not serialise), so the file is read once more at the end."""
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for piece in iter(lambda: fh.read(block), b""):
            digest.update(piece)
    return digest.hexdigest()


class UploadSessions:
    """Resumable uploads on disk: `<id>.json` (what was declared) + `<id>.part`
    (what has arrived). The offset is the length of the `.part` — read from the
    file every time, never remembered, so it cannot disagree with the bytes."""

    def __init__(self, root: str | os.PathLike[str]) -> None:
        self.root = pathlib.Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        #: upload ids with a PATCH in flight: two writers appending to one file
        #: would interleave their bytes, so the second is refused (409)
        self._busy: set = set()
        #: the streamed-PUT temp files this process is writing right now: the
        #: sweep never touches one of these (28 Dec 2026)
        self._live: set = set()

    # ── paths ────────────────────────────────────────────────────────────────

    def _meta(self, upload_id: str) -> pathlib.Path:
        return self.root / f"{upload_id}.json"

    def part(self, upload_id: str) -> pathlib.Path:
        return self.root / f"{upload_id}.part"

    def temp_file(self) -> pathlib.Path:
        """A fresh file name for a streamed PUT, on the same disk as the
        sessions (so `put_file` on a directory store can be a rename).

        The name is remembered as LIVE until `drop_temp`: the sweep of the
        orphaned temp files (`sweep_temps`) never touches a live one."""
        path = self.root / f"put-{uuid.uuid4().hex}.part"
        with self._lock:
            self._live.add(path.name)
        return path

    def drop_temp(self, path: pathlib.Path) -> None:
        """The end of a streamed PUT: the temp file goes, and is no longer live.
        Called in the `finally` of every door that took a `temp_file()`."""
        try:
            pathlib.Path(path).unlink(missing_ok=True)
        finally:
            with self._lock:
                self._live.discard(pathlib.Path(path).name)

    def sweep_temps(self, *, hours: Optional[float] = None,
                    now: Optional[float] = None) -> List[str]:
        """Drop the `put-*.part` temp files nobody is writing any more.

        A streamed PUT deletes its temp file in a `finally` — which a process
        that is killed (`docker stop` in the middle of a delivery, measured on
        the Pi on 28 Dec 2026: 4.59 GB left behind) never runs. Such a file is
        nobody's: no session points at it, its name is random, nothing can
        resume it. One is dropped when its last byte is older than `hours`
        (`upload_temp_hours()`) AND this process is not writing it (`_live`,
        checked under the same lock `temp_file` writes under). Returns the
        names dropped."""
        import time as _time
        limit = (hours if hours is not None else upload_temp_hours()) * 3600.0
        moment = now if now is not None else _time.time()
        gone: List[str] = []
        for part in self.root.glob("put-*.part"):
            with self._lock:
                if part.name in self._live:
                    continue
                try:
                    age = moment - part.stat().st_mtime
                except OSError:
                    continue
                if age > limit:
                    try:
                        part.unlink()
                    except OSError:
                        continue
                    gone.append(part.name)
        return gone

    # ── the session ──────────────────────────────────────────────────────────

    def create(self, *, room_id: str, size: int, media_type: str,
               sha256: Optional[str], author: Optional[str]) -> Dict[str, Any]:
        upload_id = uuid.uuid4().hex
        record = {
            "upload_id": upload_id, "room_id": room_id, "size": int(size),
            "media_type": media_type, "sha256": sha256, "author": author,
            "created_at": datetime.datetime.now(datetime.timezone.utc)
                                  .strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        self.part(upload_id).write_bytes(b"")
        tmp = self._meta(upload_id).with_suffix(".tmp")
        tmp.write_text(json.dumps(record, ensure_ascii=False), "utf-8")
        tmp.replace(self._meta(upload_id))
        return {**record, "offset": 0}

    def get(self, upload_id: str) -> Optional[Dict[str, Any]]:
        """The session with its CURRENT offset, or None. An id that is not one
        this class could have minted is None too: it becomes a path."""
        if not _UPLOAD_ID.match(str(upload_id or "")):
            return None
        try:
            record = json.loads(self._meta(upload_id).read_text("utf-8"))
        except (FileNotFoundError, ValueError, OSError):
            return None
        part = self.part(upload_id)
        record["offset"] = part.stat().st_size if part.is_file() else 0
        return record

    def for_room(self, room_id: str) -> List[str]:
        """The upload ids opened in this room — what `DELETE /v1/rooms/{id}`
        drops with it (half-sent files are the room's; nothing is stored yet)."""
        found = []
        for meta in self.root.glob("*.json"):
            try:
                record = json.loads(meta.read_text("utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(record, dict) and record.get("room_id") == room_id:
                found.append(str(record.get("upload_id") or meta.stem))
        return sorted(found)

    def drop(self, upload_id: str) -> None:
        if not _UPLOAD_ID.match(str(upload_id or "")):
            return
        self.part(upload_id).unlink(missing_ok=True)
        self._meta(upload_id).unlink(missing_ok=True)

    def claim(self, upload_id: str) -> bool:
        """Mark a PATCH in flight; False when one already is."""
        with self._lock:
            if upload_id in self._busy:
                return False
            self._busy.add(upload_id)
            return True

    def release(self, upload_id: str) -> None:
        with self._lock:
            self._busy.discard(upload_id)


# ── the half-arrived files of the synchronisation (28 Dec 2026) ─────────────
#
# MICRO «i file grandi nella sincronizzazione». The same idea as the sessions
# above — the partial file IS the state, its length is the offset — keyed by
# the DIGEST instead of a minted id, because what a node delivers is named by
# its content: «how far have you got with sha256:…?» has one answer whoever
# asks, and a second sender that resumes the first one's bytes finishes the
# same file (the digest is checked at the end, as always).
#
# [scelta] How long a half file is kept, and who cleans it: the RECEIVER keeps
# it after its last byte arrived, and cleans it itself, twice over: at the
# sync-bytes doors (every question «where are you?» and every piece first
# sweeps the half files older than the window) AND on its own, in the
# background (`sweep_round`, run by `app/main.py:_sync_partial_sweeper`), so
# a node nobody knocks at any more does not keep them for ever.
#
# THE WINDOW DEPENDS ON THE NODE (E.D., 28 Dec 2026). 7 days on an
# institutional node — a weekend without line on a dig, plus margin — and on
# an undeclared one, which goes on as before. [scelta] 2 days on a FIELD node
# and on a PERSONAL one: a Raspberry Pi with a small card cannot hold several
# multi-gigabyte half files (the `.3tz` of Templu Mare is 6.58 GB), and the
# person who owns a personal node has one disk for everything; two days still
# cover a day on the dig without line and the evening the line comes back,
# and the same file resumes its own half file, so only DIFFERENT files pile up.
# `EM_SYNC_PARTIAL_DAYS`, when written, wins over the kind: whoever writes it
# knows what they do.

#: days a half-arrived synchronised file is kept after its last byte, on an
#: institutional (or undeclared) node
SYNC_PARTIAL_DAYS = 7.0

#: …and on the nodes that live on a small disk: field and personal
SYNC_PARTIAL_DAYS_SMALL = 2.0

#: days by kind of node (`app/node_kind.py`); a kind not here gets SYNC_PARTIAL_DAYS
SYNC_PARTIAL_DAYS_BY_KIND = {"field": SYNC_PARTIAL_DAYS_SMALL,
                             "personal": SYNC_PARTIAL_DAYS_SMALL,
                             "institutional": SYNC_PARTIAL_DAYS}


def sync_partial_days_of_kind(environ: Optional[Dict[str, str]] = None) -> float:
    """The factory window: what the declared kind of node keeps."""
    from . import node_kind
    return SYNC_PARTIAL_DAYS_BY_KIND.get(node_kind.kind(environ), SYNC_PARTIAL_DAYS)


def sync_partial_days(environ: Optional[Dict[str, str]] = None) -> float:
    env = environ if environ is not None else os.environ
    factory = sync_partial_days_of_kind(env)
    written = (env.get("EM_SYNC_PARTIAL_DAYS") or "").strip()
    if not written:
        return factory
    try:
        days = float(written)
    except ValueError:
        return factory
    return days if days > 0 else factory


#: the background round: the first this long after start, then every…
#: [scelta] one hour — a sweep is one directory listing, and with a window of
#: two days a six-hour round would overshoot it by a quarter
SYNC_PARTIAL_SWEEP_FIRST = 300.0
SYNC_PARTIAL_SWEEP_EVERY = 3600.0


def sync_partial_sweep_on(environ: Optional[Dict[str, str]] = None) -> bool:
    """`EM_SYNC_PARTIAL_SWEEP=0` switches the background round off (the doors
    still clean)."""
    env = environ if environ is not None else os.environ
    return (env.get("EM_SYNC_PARTIAL_SWEEP") or "1").strip() != "0"


# ── the orphaned temp files of a streamed PUT (28 Dec 2026) ─────────────────
#
# [scelta] A window of their own, ONE DAY since the last byte, and not the
# window of the half files (2 or 7 days by kind of node). The half files are
# kept because they can be RESUMED: their name is the digest, and the sender
# that comes back finishes them. A `put-<random>.part` can never be resumed —
# the door that wrote it is gone, no session names it, and the next attempt
# writes a new one from zero — so every hour it is kept is disk lost and
# nothing gained; on a Pi with a small card one of them was 4.59 GB. Why not
# minutes, then: a temp file THIS process is writing is never touched (it is
# live), but a slow upload on a field line can be silent for a while and still
# be going, and the day is a margin against what this process cannot see (a
# second worker on the same directory). `EM_SYNC_PARTIAL_DAYS` does not move
# it: that variable says how long a resumable file waits for its sender, and
# a temp file has no sender to wait for.

#: hours an orphaned streamed-PUT temp file is kept after its last byte
UPLOAD_TEMP_HOURS = 24.0


def upload_temp_hours() -> float:
    return UPLOAD_TEMP_HOURS


class SyncPartials:
    """`sync-<hex>.part` (the bytes that arrived) + `sync-<hex>.json` (what the
    sender declared: size, type, room, from, when). Lives beside the upload
    sessions, on the same disk, so `put_file` on a directory store is a rename."""

    def __init__(self, root: str | os.PathLike[str]) -> None:
        self.root = pathlib.Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._busy: set = set()

    def part(self, hex_digest: str) -> pathlib.Path:
        return self.root / f"sync-{hex_digest}.part"

    def _meta(self, hex_digest: str) -> pathlib.Path:
        return self.root / f"sync-{hex_digest}.json"

    def offset(self, hex_digest: str, size: int) -> int:
        """How many bytes of this file are here. A half file declared with a
        DIFFERENT size is not this file's beginning: it is dropped and the
        answer is 0 (the digest names one content, so one size — a second size
        is a sender that is wrong, and its bytes are not to be finished)."""
        if not _HEX64.match(str(hex_digest or "")):
            return 0
        part = self.part(hex_digest)
        if not part.is_file():
            return 0
        meta = self.meta(hex_digest)
        if meta is None or int(meta.get("size") or -1) != int(size):
            self.drop(hex_digest)
            return 0
        got = part.stat().st_size
        if got > int(size):
            self.drop(hex_digest)
            return 0
        return got

    def meta(self, hex_digest: str) -> Optional[Dict[str, Any]]:
        try:
            return json.loads(self._meta(hex_digest).read_text("utf-8"))
        except (FileNotFoundError, ValueError, OSError):
            return None

    def open(self, hex_digest: str, *, size: int, media_type: str, room_id: str,
             sender: str, via: str = "delivery") -> None:
        """Start a half file (offset 0): an empty `.part` and its declaration.
        `via`: `delivery` (a peer sends it here) or `pull` (this node takes it
        from the peer) — the same half file either way, keyed by the digest."""
        record = {"ref": f"sha256:{hex_digest}", "size": int(size), "media_type": media_type,
                  "room_id": room_id, "from": sender, "via": via,
                  "created_at": datetime.datetime.now(datetime.timezone.utc)
                                        .strftime("%Y-%m-%dT%H:%M:%SZ")}
        self.part(hex_digest).write_bytes(b"")
        tmp = self._meta(hex_digest).with_suffix(".tmp")
        tmp.write_text(json.dumps(record, ensure_ascii=False), "utf-8")
        tmp.replace(self._meta(hex_digest))

    def drop(self, hex_digest: str) -> None:
        if not _HEX64.match(str(hex_digest or "")):
            return
        self.part(hex_digest).unlink(missing_ok=True)
        self._meta(hex_digest).unlink(missing_ok=True)

    def claim(self, hex_digest: str) -> bool:
        with self._lock:
            if hex_digest in self._busy:
                return False
            self._busy.add(hex_digest)
            return True

    def release(self, hex_digest: str) -> None:
        with self._lock:
            self._busy.discard(hex_digest)

    def sweep(self, *, days: Optional[float] = None, now: Optional[float] = None) -> List[str]:
        """Drop the half files whose last byte is older than `days`. Returns
        the refs dropped. One being written right now is never touched."""
        import time as _time
        limit = (days if days is not None else sync_partial_days()) * 86400.0
        moment = now if now is not None else _time.time()
        gone: List[str] = []
        for part in self.root.glob("sync-*.part"):
            hex_digest = part.stem[len("sync-"):]
            if not _HEX64.match(hex_digest):
                continue
            # under the lock: the round in the background runs in a thread of
            # its own, and a piece that `claim`s between «not busy» and «drop»
            # would lose its half file under its feet
            with self._lock:
                if hex_digest in self._busy:
                    continue
                try:
                    age = moment - part.stat().st_mtime
                except OSError:
                    continue
                if age > limit:
                    self.drop(hex_digest)
                    gone.append(f"sha256:{hex_digest}")
        return gone

    def listing(self) -> List[Dict[str, Any]]:
        """What is half-arrived here: ref, declared size, bytes here, last byte."""
        out = []
        for part in sorted(self.root.glob("sync-*.part")):
            hex_digest = part.stem[len("sync-"):]
            meta = self.meta(hex_digest) or {}
            try:
                st = part.stat()
            except OSError:
                continue
            out.append({"ref": f"sha256:{hex_digest}", "size": meta.get("size"),
                        "arrived": st.st_size, "room_id": meta.get("room_id"),
                        "from": meta.get("from"), "via": meta.get("via") or "delivery",
                        "last_byte_at": datetime.datetime.fromtimestamp(
                            st.st_mtime, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")})
        return out


class PartialKeeper:
    """ONE file this node is TAKING from a peer, kept on disk as it comes (28 Dec 2026).

    MICRO «il ritiro dei file grandi». The pull's side of `SyncPartials`: the
    same half file a delivery that comes IN writes (`sync-<hex>.part`, keyed by
    the digest), so it survives a restart the same way, the same window and
    the same round clean it, and a file half taken and then half delivered by
    another node is still ONE half file. What this adds is the writing from
    this end: the transport hands it the bytes a slice at a time (`write`),
    never the whole file.

    `store(path, hex, size, media_type)` hands the finished file to the asset
    store (a rename on a directory store) and records its home; it is the
    caller's, because the store lives in `app/main.py`.

    Used as: `claim()` (False: someone is writing this digest here right now),
    `offset()`, `begin()` or `resume()`, `write(data)`…, `finish()` → `why`
    («» when stored), `release()` in a `finally`."""

    def __init__(self, partials: "SyncPartials", ref: str, size: int, media_type: str, *,
                 room_id: str, sender: str, store: Any) -> None:
        self.partials = partials
        self.ref = ref
        self.hex = normalise_sha256(ref) or ""
        self.size = int(size)
        self.media_type = media_type or "application/octet-stream"
        self.room_id = room_id
        self.sender = sender
        self._store = store
        self._fh: Any = None
        #: the running hash, when this run wrote the file from byte 0: then the
        #: file need not be read again at the end (as the PATCH door does)
        self._hasher: Any = None
        self._claimed = False

    def claim(self) -> bool:
        if not self.hex:
            return False
        self._claimed = self.partials.claim(self.hex)
        return self._claimed

    def release(self) -> None:
        self._close()
        if self._claimed:
            self.partials.release(self.hex)
            self._claimed = False

    def offset(self) -> int:
        """The bytes of this file already here (a half file of another size is
        not this file's beginning, and is dropped: `SyncPartials.offset`)."""
        if self._fh is not None:
            self._fh.flush()
        return self.partials.offset(self.hex, self.size)

    def begin(self) -> None:
        """From byte 0: an empty half file and its declaration (`via: pull`)."""
        self._close()
        self.partials.open(self.hex, size=self.size, media_type=self.media_type,
                           room_id=self.room_id, sender=self.sender, via="pull")
        self._hasher = hashlib.sha256()
        self._fh = open(self.partials.part(self.hex), "ab")

    def resume(self) -> None:
        """From where the half file is: the hash is made again at the end."""
        self._close()
        self._hasher = None
        self._fh = open(self.partials.part(self.hex), "ab")

    def write(self, data: bytes) -> None:
        """A slice, appended and flushed: a process killed after this call
        leaves these bytes on disk, and the next offset counts them."""
        self._fh.write(data)
        self._fh.flush()
        if self._hasher is not None:
            self._hasher.update(data)

    def _close(self) -> None:
        if self._fh is not None:
            try:
                self._fh.close()
            finally:
                self._fh = None

    def finish(self) -> str:
        """The last byte is here: verify the digest, store, drop the half file.
        `''` when stored; otherwise why — and a file that is not the digest is
        DISCARDED (finishing it would finish the wrong thing)."""
        self._close()
        part = self.partials.part(self.hex)
        try:
            got = part.stat().st_size
        except OSError:
            return f"the half file of {self.ref} is gone from this disk"
        if got != self.size:
            return f"{got} of {self.size} bytes of {self.ref} are here: not finished"
        digest = self._hasher.hexdigest() if self._hasher is not None else sha256_of_file(part)
        if digest != self.hex:
            self.partials.drop(self.hex)
            return (f"the {self.size} bytes that came are sha256:{digest}, not {self.ref}: "
                    "discarded, the next round takes it again from 0")
        self._store(part, digest, self.size, self.media_type)
        self.partials.drop(self.hex)
        return ""


def describe(sessions: UploadSessions) -> str:
    where = str(sessions.root)
    if where.startswith(tempfile.gettempdir()):
        return f"temp directory ({where} — survives a restart of the process, " \
               f"not of the machine)"
    return f"directory ({where})"


#: This process's sessions. Replaced by tests on the module, so read it as
#: `uploads.SESSIONS` and never bind the name at import.
SESSIONS = UploadSessions(upload_dir_from_env())

#: The half-arrived synchronised files of this process, beside the sessions.
#: Replaced by tests on the module, like `SESSIONS`.
SYNC_PARTIALS = SyncPartials(upload_dir_from_env())


def sweep_round() -> List[str]:
    """One round of the background cleaning: the module's SYNC_PARTIALS (read
    at the call, so a test that replaces it is the one swept), with the window
    of this node. Says in the log what it dropped; says nothing otherwise."""
    import logging
    gone = SYNC_PARTIALS.sweep()
    if gone:
        logging.getLogger("stratigraph.sync").info(
            "half-arrived files older than %g days dropped: %s",
            sync_partial_days(), ", ".join(gone))
    # the same round looks at the orphaned temp files of a streamed PUT (28 Dec
    # 2026): a process killed mid-upload never ran the `finally` that deletes them
    temps = SESSIONS.sweep_temps()
    if temps:
        logging.getLogger("stratigraph.sync").info(
            "orphaned upload temp files older than %g hours dropped: %s",
            upload_temp_hours(), ", ".join(temps))
    return gone + temps
