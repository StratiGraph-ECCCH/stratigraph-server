"""The asset store: a room provides a graph AND the bytes it refers to.

P4.2 gave a room its graph (the snapshot store). This is the other half: a study
is not only a set of assertions, it is also the models and the photographs those
assertions point at, and a room that could hold the first without the second
would push every collaborator back to sending files by hand.

Same shape as `store.py`, and for the same reason: **the durable truth is not on
the process's disk.** The interface is three methods, the implementation for
tests keeps bytes in memory, and the production one is an S3 bucket — a line
of configuration, not a rewrite.

**Content-addressed.** The reference IS the digest of the content
(`sha256:<hex>`), which buys three things at once and no cleverness:

* **dedup is free** — the same bytes put twice are one object, because they have
  the same name. Two people who promote the same model do not fill a bucket.
* **the reference is verifiable** — a client that fetches an asset can check what
  it got, without asking anybody. That is what makes `checksum` on a ResourceNode
  a fact rather than a hope.
* **immutability** — an object cannot be replaced under a reference that still
  points at it. A citation stays a citation.

The digest travels WITH its algorithm (`sha256:…`), the same rule the shelf's
checksum follows: a bare hex string is unreadable in two years.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import pathlib
import threading
from typing import Any, Dict, List, Optional, Protocol, runtime_checkable

from . import s3client


#: What a room's assets are addressed by. The prefix is not decoration: it is
#: what lets a reader know how to verify, and what lets us change algorithm one
#: day without every old reference becoming ambiguous.
DIGEST_PREFIX = "sha256"


def content_id(data: bytes) -> str:
    """`sha256:<hex>` of the bytes — the name an asset has for ever."""
    return f"{DIGEST_PREFIX}:{hashlib.sha256(data).hexdigest()}"


#: `runtime_checkable` so a TEST can ask «who implements this?» instead of
#: keeping a list of the backends beside the backends. Added 2026-10-08 with
#: `delete`: it is what lets `tests/test_il_verbo_che_manca.py` discover the
#: implementations FROM the protocol, so a store PSNC has not written yet is
#: under the gate before it exists. It checks method PRESENCE and nothing else,
#: which is exactly what «implements this interface» means here.
@runtime_checkable
class AssetStore(Protocol):
    """Put bytes, get bytes, ask about bytes, take bytes out. Nothing else.

    **One optional capability beside the four verbs: `read_range(ref, start,
    length)`** — the bytes `[start, start+length)` without moving the rest
    (2026-10-24, for HTTP `Range` on `get_asset`). Optional and NOT a fifth
    verb on purpose: a store that cannot seek is still a store, and
    `get_asset` falls back to `get` + a slice for it — correct, only slower.
    All three implementations here offer it, and
    `tests/test_get_asset_range.py` checks that they do.

    **A second optional capability: `put_file(path, sha256, size, media_type)`**
    (2026-10-03, U1 · big uploads) — store a file that is ALREADY on disk and
    whose digest the caller has already computed while it arrived, without ever
    holding it in memory. `put(data)` takes `bytes`, which for a 2 GB scan or a
    folder of raw photographs means a 2 GB `bytes` object inside the server.
    Optional for the same reason as `read_range`: the upload door falls back to
    `put(path.read_bytes())` for a store that lacks it — correct, only heavy.
    The caller owns the file: a store may MOVE it (the directory store does,
    when it can) and the caller deletes whatever is left.
    """

    def put(self, data: bytes, media_type: str) -> Dict[str, Any]:
        """Store `data`; return `{ref, sha256, media_type, size, created}`.

        `created` is False when the object was already there — a caller that
        wants to report "dedup" can, and one that does not can ignore it.
        """

    def get(self, ref: str) -> Optional[bytes]:
        """The bytes behind a reference, or None."""

    def head(self, ref: str) -> Optional[Dict[str, Any]]:
        """`{ref, sha256, media_type, size}` without moving the bytes."""

    def delete(self, ref: str) -> Dict[str, Any]:
        """Remove the bytes behind `ref`. `{ref, removed}` — never `None`.

        **E IL DOPPIONE DICHIARATO DEVE DIRE LA STESSA COSA** (23 dic 2026).
        StratiField tiene una copia dichiarata di questo modulo — come di
        `auth.py` — e il 23 dicembre vi ha aggiunto un `delete` che torna un
        `bool`. Qui la forma è e resta il dizionario: è quella che la porta
        dell'operatore già legge, e due forme per lo stesso verbo sono il modo
        in cui, al terzo servizio, qualcuno scrive `if store.delete(ref):` su
        un dizionario che è sempre vero. La copia si allinea a questa.

        ════════════════════════════════════════════════════════════════════════
        THE FOURTH VERB, added 2026-10-08, and it goes HERE and not in a bucket.

        Until now this interface could put, get and ask. The only way to take
        something out was inside the object store, by hand — an asymmetry whose cost is
        paid by whoever has to explain, to somebody whose photograph should not
        have been uploaded, that the node cannot forget.

        **It is in the protocol rather than in a backend on purpose.** The
        object store under it already changed once (the one the dev stack first
        ran stopped being supported for the community; it runs RustFS now) and PSNC may
        propose a store of their own; a deletion written against one vendor
        would be a debt paid twice.
        Three implementations already exercise these three methods, which is the
        evidence that a fourth will fit — and `tests/test_il_verbo_che_manca.py`
        discovers the implementations FROM THIS PROTOCOL rather than listing
        them, so a store nobody has written yet is already under the gate.

        Two properties, and they are properties rather than preferences:

        * **IDEMPOTENT.** Deleting twice is not an error. The second call says
          «it was not there» and does not raise: a cleanup that fails on the
          already-clean is a cleanup nobody runs a second time.
        * **IT SAYS WHAT IT DID.** `removed: True` means it was there and is
          gone; `removed: False` means there was nothing to remove. Two
          different reports for an operator, and `None` would be neither.

        What this method does NOT decide is WHETHER the bytes may go. Nothing
        here knows how many rooms point at a digest — that is
        `POST /v1/admin/assets/forget`'s question, and answering it in two
        places would be two answers.
        """


class InMemoryAssetStore:
    """For tests and a single-process laptop run — and it says so.

    Not the deployment target: it dies with the process, which is exactly the
    property the S3 implementation exists to remove.
    """

    def __init__(self) -> None:
        self._blobs: Dict[str, bytes] = {}
        self._meta: Dict[str, Dict[str, Any]] = {}
        self._lock = threading.Lock()

    def put(self, data: bytes, media_type: str) -> Dict[str, Any]:
        ref = content_id(data)
        with self._lock:
            existed = ref in self._blobs
            if not existed:
                self._blobs[ref] = bytes(data)
                self._meta[ref] = {"ref": ref, "sha256": ref.split(":", 1)[1],
                                   "media_type": media_type, "size": len(data)}
        info = dict(self._meta[ref])
        info["created"] = not existed
        return info

    def put_file(self, path: str | os.PathLike[str], sha256: str, size: int,
                 media_type: str) -> Dict[str, Any]:
        """Memory is where this store keeps bytes, so the file is read — the
        capability is here so the upload door takes ONE path for every store."""
        info = self.put(pathlib.Path(path).read_bytes(), media_type)
        if info["sha256"] != sha256:      # the caller's digest is a claim: check
            raise ValueError(f"put_file: the file is {info['sha256']}, "
                             f"not {sha256}")
        return info

    def get(self, ref: str) -> Optional[bytes]:
        with self._lock:
            return self._blobs.get(ref)

    def head(self, ref: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            meta = self._meta.get(ref)
        return dict(meta) if meta else None

    def read_range(self, ref: str, start: int, length: int) -> Optional[bytes]:
        with self._lock:
            blob = self._blobs.get(ref)
        return None if blob is None else blob[start:start + length]

    def delete(self, ref: str) -> Dict[str, Any]:
        with self._lock:
            existed = ref in self._blobs
            self._blobs.pop(ref, None)
            self._meta.pop(ref, None)
        return {"ref": ref, "removed": existed}

    def refs(self) -> List[str]:
        """Every reference this store holds.

        ════════════════════════════════════════════════════════════════════════
        WHY THIS EXISTS, AND WHY IT DID NOT (measured 2026-10-08)

        `main._stored_digests()` asks a store for `refs`, `digests` or `keys` and
        falls back to a `_data` dict. **No implementation had any of the four**,
        so `orphan_assets` in `/v1/admin/storage` has been `[]` since the report
        was written — on every backend, not only on the S3 one. The console
        said «None reported. Note that a store which cannot enumerate (the
        object store, on purpose…)», and the parenthetical made a general
        emptiness look like one store's policy.

        So the two LOCAL stores answer now, and S3 deliberately still does
        not: listing a shared bucket on a page load is an expensive question,
        and `storage.js`'s rule — the browser never addresses the store — is
        untouched either way. A report that is silently partial is worse than
        one that says so; a report that is silently EMPTY is worse than both.
        """
        with self._lock:
            return sorted(self._blobs)

    def count(self) -> int:
        """How many distinct objects — the number a dedup test measures."""
        with self._lock:
            return len(self._blobs)


class DirectoryAssetStore:
    """A directory of content-addressed files. Local runs and tests that want to
    see the bytes; explicitly not the answer for replicas."""

    def __init__(self, root: str | os.PathLike[str]) -> None:
        self.root = pathlib.Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, ref: str) -> pathlib.Path:
        digest = ref.split(":", 1)[-1]
        safe = "".join(c for c in digest if c.isalnum())
        # two levels of fan-out: a directory with a hundred thousand entries in
        # it is a directory nothing can list
        return self.root / safe[:2] / safe[2:4] / safe

    def put(self, data: bytes, media_type: str) -> Dict[str, Any]:
        ref = content_id(data)
        path = self._path(ref)
        existed = path.is_file()
        if not existed:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_bytes(data)
            tmp.replace(path)                      # a reader never sees half a file
            path.with_suffix(".type").write_text(media_type, encoding="utf-8")
        return {"ref": ref, "sha256": ref.split(":", 1)[1], "media_type": media_type,
                "size": len(data), "created": not existed}

    def put_file(self, path: str | os.PathLike[str], sha256: str, size: int,
                 media_type: str) -> Dict[str, Any]:
        """A RENAME when the file is on the same filesystem, a streamed copy
        when it is not — never the whole file in memory.

        The digest is the caller's (computed while the bytes arrived); it is not
        recomputed here, because a second pass over 2 GB is exactly the cost
        this method exists to avoid, and the only caller is the upload door that
        hashed every byte it wrote.
        """
        import shutil

        ref = f"{DIGEST_PREFIX}:{sha256}"
        target = self._path(ref)
        existed = target.is_file()
        if not existed:
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_suffix(".tmp")
            try:
                os.replace(path, tmp)                  # same filesystem: free
            except OSError:
                with open(path, "rb") as src, open(tmp, "wb") as dst:
                    shutil.copyfileobj(src, dst, 1024 * 1024)
            tmp.replace(target)                        # never half a file
            target.with_suffix(".type").write_text(media_type, encoding="utf-8")
        return {"ref": ref, "sha256": sha256, "media_type": media_type,
                "size": int(size), "created": not existed}

    def get(self, ref: str) -> Optional[bytes]:
        path = self._path(ref)
        return path.read_bytes() if path.is_file() else None

    def read_range(self, ref: str, start: int, length: int) -> Optional[bytes]:
        """A seek and a read: the rest of the file never leaves the disk."""
        path = self._path(ref)
        if not path.is_file():
            return None
        with path.open("rb") as fh:
            fh.seek(start)
            return fh.read(length)

    def head(self, ref: str) -> Optional[Dict[str, Any]]:
        path = self._path(ref)
        if not path.is_file():
            return None
        type_file = path.with_suffix(".type")
        media = type_file.read_text(encoding="utf-8").strip() if type_file.is_file() \
            else "application/octet-stream"
        return {"ref": ref, "sha256": ref.split(":", 1)[1], "media_type": media,
                "size": path.stat().st_size}

    def delete(self, ref: str) -> Dict[str, Any]:
        """The blob and its `.type` sidecar, and the fan-out directories that
        are left empty.

        The sidecar matters: `put` writes two files and a `delete` that removed
        one would leave a store where `head` says nothing and a stray
        `<digest>.type` stays for ever. Measured by writing the test first —
        the first version left it behind.

        The empty directories are swept because the fan-out exists to keep a
        directory listable, and two levels of empty folders per forgotten
        object is the same problem arriving from the other side. `rmdir` and
        not `rmtree`: it refuses when something is still in there, which is
        exactly the check we want and not a risk to take.
        """
        path = self._path(ref)
        existed = path.is_file()
        path.unlink(missing_ok=True)
        path.with_suffix(".type").unlink(missing_ok=True)
        for parent in (path.parent, path.parent.parent):
            try:
                if parent != self.root:
                    parent.rmdir()
            except OSError:
                break              # not empty: somebody else's digest lives here
        return {"ref": ref, "removed": existed}

    def refs(self) -> List[str]:
        """Every reference on disk — walked, not indexed.

        See `InMemoryAssetStore.refs` for why this was missing and what it
        costs. Cheap here for the reason the fan-out exists: two levels of
        directories, so this is a walk over a tree and never a listing of one
        enormous folder.

        The `.type` sidecars are skipped by NAME LENGTH and not by suffix: a
        digest is 64 hex characters, and `<digest>.type` is not. Checking the
        shape is what keeps a stray file in the tree from being reported as an
        asset the store holds.
        """
        found = []
        for path in self.root.rglob("*"):
            if not path.is_file():
                continue
            name = path.name
            if len(name) == 64 and all(c in _HEX for c in name.lower()):
                found.append(f"{DIGEST_PREFIX}:{name}")
        return sorted(found)


class S3AssetStore:
    """The deployment implementation: one bucket, one object per digest.

    **This is the production store**, not a development double. A local FCN and
    an institutional node are the same service with different addresses, so they
    run the same class; `dev-stack/` only puts an object store next to it on a
    laptop.

    **Plain S3, through `boto3`.** The service behind it is any S3-compatible
    store: RustFS in the dev stack (`dev-stack/`), whatever the institution runs
    in production. Every call below is a standard S3 operation (HeadBucket,
    CreateBucket, HeadObject, PutObject — multipart for `put_file` —, GetObject
    with a Range, DeleteObject), and the client is built in one place
    (`s3client.make_client`: path-style addressing, SigV4, bounded timeouts),
    because the settings that make a client talk to a store that is not Amazon
    are the ones that are easy to get wrong once in four. Nothing here uses a
    vendor's admin API, policies, notifications or console.

    The object KEY is the digest itself (`<hex>`, without the `sha256:` prefix —
    the prefix belongs to the reference, not to the bucket's namespace). That is
    what buys the three properties the interface promises, and it buys them from
    S3 rather than from code we would have to keep correct:

    * **dedup** — the same bytes have the same key, so a second upload overwrites
      an identical object instead of making a second one;
    * **immutability in practice** — an object cannot change under a reference
      that still points at it, because a different content is a different key;
    * **verifiability** — anybody can hash what they fetched and check.

    The `boto3` client is an OPTIONAL dependency (`pip install StratiGraph Server[s3]`).
    A build without it fails **here**, at construction, with a sentence — not at
    the first upload with a stack trace from inside a request.
    """

    def __init__(self, endpoint: str, access_key: str, secret_key: str,
                 bucket: str, secure: bool = True) -> None:
        try:
            self._client = s3client.make_client(endpoint, access_key,
                                                secret_key, secure)
        except ImportError as exc:   # pragma: no cover — depends on the build
            raise RuntimeError(
                "the S3 asset store needs the `boto3` client (an S3 client, "
                "whatever the store behind it), which this build does not "
                "have: install StratiGraph Server[s3] (or unset the S3 "
                "environment and use EM_ASSET_DIR)") from exc

        self.bucket = bucket
        self.endpoint = endpoint
        self.secure = secure
        self._ensure_bucket()
        #: what a stranger without a key can do with the bucket, measured at
        #: start by `check_private` (MICRO-DTC3); None until it is measured
        self.privacy: Optional[Dict[str, Any]] = None

    def _ensure_bucket(self) -> None:
        """The bucket must exist before the first upload, and saying WHY it does
        not is the whole value of checking at start-up.

        Created when missing, because a room that cannot store its first asset is
        not a room. If creation fails the process refuses to start with the two
        causes named — a bucket that is not there and credentials that may not be
        allowed to make one look identical from a stack trace.
        """
        ClientError = s3client.client_error()

        try:
            s3client.ensure_bucket(self._client, self.bucket)
        except ClientError as exc:
            raise RuntimeError(
                f"the asset bucket '{self.bucket}' is not usable at "
                f"{self.endpoint}: {s3client.error_code(exc)}. Either it does "
                f"not exist and these credentials may not create it, or they "
                f"may not read it — create the bucket in the object store, or "
                f"give the key access to it") from exc
        except Exception as exc:      # network, DNS, TLS: not an S3 answer at all
            raise RuntimeError(
                f"the object store at {self.endpoint} did not answer: {exc}. "
                f"StratiGraph Server will not start without the store it is configured "
                f"to write to") from exc

    def check_private(self) -> Dict[str, Any]:
        """The bucket is private BY RULE (MICRO-DTC3): measure it.

        An anonymous GET of an object — a real one when the bucket has any
        (listed with the node's own key, one key, no more), else a key that
        cannot exist — and an anonymous listing. → `self.privacy`, with
        `checked_at`, `endpoint` and `bucket` beside the answer. Never raises:
        what to do with «not private» or «could not tell» is the caller's.
        """
        key = None
        try:
            for obj in s3client.iter_objects(self._client, self.bucket):
                key = obj["key"]
                break
        except Exception:  # noqa: BLE001 — no key to try: the probe key will do
            key = None
        said = s3client.anonymous_access(self.endpoint, self.secure, self.bucket, key=key)
        import datetime as _dt
        said.update({
            "checked_at": _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0)
            .isoformat().replace("+00:00", "Z"),
            "endpoint": self.endpoint, "bucket": self.bucket})
        self.privacy = said
        return said

    # ── the interface ────────────────────────────────────────────────────────

    def _key(self, ref: str) -> str:
        return ref.split(":", 1)[-1]

    def put(self, data: bytes, media_type: str) -> Dict[str, Any]:
        ref = content_id(data)
        key = self._key(ref)
        existed = s3client.exists(self._client, self.bucket, key)
        if not existed:
            self._client.put_object(Bucket=self.bucket, Key=key, Body=bytes(data),
                                    ContentLength=len(data),
                                    ContentType=media_type)
        return {"ref": ref, "sha256": key, "media_type": media_type,
                "size": len(data), "created": not existed}

    def put_file(self, path: str | os.PathLike[str], sha256: str, size: int,
                 media_type: str) -> Dict[str, Any]:
        """`upload_file`: a multipart upload read from the file, part by part
        (`_TRANSFER`: 8 MiB parts) — what the server holds at any moment is a
        few parts, not the object. Asked first with a HEAD, like `put`, so the
        same bytes twice are one object and the answer says `created: false`."""
        key = sha256
        existed = s3client.exists(self._client, self.bucket, key)
        if not existed:
            self._client.upload_file(str(path), self.bucket, key,
                                     ExtraArgs={"ContentType": media_type},
                                     Config=_transfer_config())
        return {"ref": f"{DIGEST_PREFIX}:{key}", "sha256": key,
                "media_type": media_type, "size": int(size),
                "created": not existed}

    def get(self, ref: str) -> Optional[bytes]:
        try:
            response = self._client.get_object(Bucket=self.bucket,
                                               Key=self._key(ref))
        except Exception as exc:                   # noqa: BLE001 — re-raised
            if s3client.is_not_found(exc):
                return None
            raise
        return s3client.read_body(response)

    def read_range(self, ref: str, start: int, length: int) -> Optional[bytes]:
        """`GetObject` with `Range: bytes=a-b`, i.e. an S3 ranged GET: the store
        sends only these bytes, so a tile read from the end of a 200 MB `.3tz`
        costs the tile and not the archive.

        An EMPTY interval is answered without a GET: `bytes=a-(a-1)` is not a
        range S3 accepts, and the answer — nothing, if the object is there — is
        the one every other store gives for `length == 0`."""
        if length <= 0:
            return b"" if self.head(ref) is not None else None
        try:
            response = self._client.get_object(
                Bucket=self.bucket, Key=self._key(ref),
                Range=f"bytes={int(start)}-{int(start) + int(length) - 1}")
        except Exception as exc:                   # noqa: BLE001 — re-raised
            if s3client.is_not_found(exc):
                return None
            raise
        return s3client.read_body(response)

    def head(self, ref: str) -> Optional[Dict[str, Any]]:
        """Size and type **without moving the bytes** — a `HEAD`, not a `GET`.

        Worth its own method precisely because an asset can be a hundred
        megabytes: asking "is it there, how big is it" must not cost a download.
        """
        try:
            stat = self._client.head_object(Bucket=self.bucket, Key=self._key(ref))
        except Exception as exc:                   # noqa: BLE001 — re-raised
            if s3client.is_not_found(exc):
                return None
            raise
        return {"ref": ref, "sha256": self._key(ref),
                "media_type": stat.get("ContentType") or "application/octet-stream",
                "size": int(stat.get("ContentLength") or 0)}

    #: NO `refs()` HERE, and it is a decision rather than an omission. The
    #: client can list a bucket; this class does not offer it, so
    #: `main._stored_digests()` gets nothing and the orphan report says it
    #: cannot enumerate instead of returning a partial list. Listing a shared
    #: bucket on a page load is an expensive question, and the two local stores
    #: answer it for the runs where it is cheap. Read `InMemoryAssetStore.refs`
    #: for the measurement that put those two there.

    def delete(self, ref: str) -> Dict[str, Any]:
        """`DeleteObject`, and the HEAD before it is what makes the answer
        honest.

        S3 deletion is idempotent by design: removing a key that is not there
        succeeds. That is the right behaviour and the wrong REPORT — an operator
        told «removed» about an object that was never in the bucket learns
        nothing. So it asks first, and the two answers stay distinguishable.

        The race is named and accepted: between the HEAD and the delete
        somebody could upload the same bytes, and then `removed: True` would be
        about an object that came back. It is a content-addressed store, so what
        came back IS the same bytes — the report is imprecise about the instant
        and correct about the state, which is the trade a lock across a network
        would not improve.
        """
        key = self._key(ref)
        existed = s3client.exists(self._client, self.bucket, key)
        if existed:
            self._client.delete_object(Bucket=self.bucket, Key=key)
        return {"ref": ref, "removed": existed}


def _transfer_config() -> Any:
    """How `put_file` cuts a file into parts: 8 MiB from 8 MiB up, a handful of
    parts in flight. Built at the call, because `boto3` is optional and this
    module is imported on every node."""
    from boto3.s3.transfer import TransferConfig  # type: ignore

    mib = 1024 * 1024
    return TransferConfig(multipart_threshold=8 * mib, multipart_chunksize=8 * mib,
                          max_concurrency=4)


#: The S3 settings, ONE spelling: `EM_ASSET_S3_*` — what the Ansible role
#: writes, and a name that is true whatever store answers.
_S3_KEYS = {
    "endpoint": "EM_ASSET_S3_ENDPOINT",
    "access_key": "EM_ASSET_S3_ACCESS_KEY",
    "secret_key": "EM_ASSET_S3_SECRET_KEY",
    "bucket": "EM_ASSET_S3_BUCKET",
    "secure": "EM_ASSET_S3_SECURE",
}

log = logging.getLogger("stratigraph.assets")


def _setting(env: Dict[str, str], field: str) -> str:
    return (env.get(_S3_KEYS[field]) or "").strip()


def _s3_settings(env: Dict[str, str]) -> Optional[Dict[str, Any]]:
    """The S3 configuration, or None when there is none at all.

    Raises when it is HALF there. That is the whole point of this function: a
    deployment that believes it writes to the shared bucket and quietly writes
    to a local directory instead is a data-loss story, and it is silent until it
    is expensive — the same rule `auth.py` applies to a half-configured realm.
    """
    found = {field: _setting(env, field)
             for field in ("endpoint", "access_key", "secret_key", "bucket")}
    given = [field for field, value in found.items() if value]
    if not given:
        return None
    missing = [field for field, value in found.items() if not value]
    if missing:
        raise RuntimeError(
            "the S3 asset store is half configured: "
            f"{', '.join(sorted(given))} given, {', '.join(sorted(missing))} "
            "missing. StratiGraph Server will not fall back to a local directory the "
            "operator did not ask for — set all four "
            "(EM_ASSET_S3_ENDPOINT / EM_ASSET_S3_ACCESS_KEY / "
            "EM_ASSET_S3_SECRET_KEY / EM_ASSET_S3_BUCKET) or none of them.")
    secure_raw = _setting(env, "secure").lower()
    if secure_raw:
        secure = secure_raw in ("1", "true", "yes", "on")
    else:
        # not stated: believe the endpoint. `http://` means somebody chose plain
        # HTTP (a laptop, a private network); anything else defaults to TLS,
        # because guessing wrong in that direction is the safe way to be wrong.
        secure = not found["endpoint"].startswith("http://")
    found["secure"] = secure
    return found


class ReferenceAssetStore:
    """N2 · the store of a PERSONAL node (decided by E.D., 4 Oct 2026).

    A node on one's own computer runs the web tools and the rooms; it does
    **not keep the files**. «Upload to the room» of a file inside the project's
    standard tree (``root``) registers it BY REFERENCE — its sha256 and its path
    in the tree — and copies no byte: the real custody stays the folder tree,
    which belongs on a backed-up disk. Reading follows the reference and checks
    the digest: a file changed since is no longer these bytes, and answers None.

    Bytes that arrive by a normal upload (a file from outside the tree, a photo
    from the phone) go to ``fallback``, a directory store, and that is said by
    :func:`describe`.
    """

    INDEX = "references.json"

    def __init__(self, root: str | os.PathLike[str], fallback: "DirectoryAssetStore") -> None:
        self.root = pathlib.Path(root).resolve()
        self.fallback = fallback
        self._index_path = pathlib.Path(fallback.root) / self.INDEX
        try:
            self._index: Dict[str, str] = json.loads(self._index_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self._index = {}

    def _save(self) -> None:
        tmp = self._index_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._index, indent=1, sort_keys=True), encoding="utf-8")
        tmp.replace(self._index_path)

    def register(self, path: str | os.PathLike[str], sha256: Optional[str] = None,
                 media_type: str = "application/octet-stream") -> Dict[str, Any]:
        """Record a file of the tree by reference. Refused outside ``root``, and
        when the bytes are not the ``sha256`` the client said."""
        full = pathlib.Path(path).resolve()
        if self.root not in full.parents:
            raise PermissionError(f"{full} is not inside the project tree {self.root}")
        if not full.is_file():
            raise FileNotFoundError(str(full))
        h = hashlib.sha256()
        with full.open("rb") as fh:
            for block in iter(lambda: fh.read(1 << 20), b""):
                h.update(block)
        digest = h.hexdigest()
        if sha256 and sha256.split(":")[-1].lower() != digest:
            raise ValueError(f"the file is sha256:{digest}, not {sha256}")
        rel = str(full.relative_to(self.root))
        created = self._index.get(digest) != rel
        self._index[digest] = rel
        self._save()
        return {"ref": f"{DIGEST_PREFIX}:{digest}", "sha256": digest, "media_type": media_type,
                "size": full.stat().st_size, "created": created, "by_reference": True,
                "path": rel}

    def _referenced(self, ref: str) -> Optional[pathlib.Path]:
        rel = self._index.get(ref.split(":", 1)[-1])
        if not rel:
            return None
        full = self.root / rel
        return full if full.is_file() else None

    def put(self, data: bytes, media_type: str) -> Dict[str, Any]:
        return self.fallback.put(data, media_type)

    def put_file(self, path, sha256: str, size: int, media_type: str) -> Dict[str, Any]:
        return self.fallback.put_file(path, sha256, size, media_type)

    def get(self, ref: str) -> Optional[bytes]:
        full = self._referenced(ref)
        if full is not None:
            data = full.read_bytes()
            return data if content_id(data) == ref else None
        return self.fallback.get(ref)

    def read_range(self, ref: str, start: int, length: int) -> Optional[bytes]:
        full = self._referenced(ref)
        if full is not None:
            with full.open("rb") as fh:
                fh.seek(start)
                return fh.read(length)
        return self.fallback.read_range(ref, start, length)

    def head(self, ref: str) -> Optional[Dict[str, Any]]:
        full = self._referenced(ref)
        if full is not None:
            import mimetypes
            return {"ref": ref, "sha256": ref.split(":", 1)[1],
                    "media_type": mimetypes.guess_type(full.name)[0] or "application/octet-stream",
                    "size": full.stat().st_size, "by_reference": True}
        return self.fallback.head(ref)

    def delete(self, ref: str) -> Dict[str, Any]:
        digest = ref.split(":", 1)[-1]
        if self._index.pop(digest, None) is not None:
            self._save()
            return {"ref": ref, "deleted": True, "by_reference": True}
        return self.fallback.delete(ref)

    def stored_bytes(self) -> int:
        """What the NODE holds (the fallback directory), not what it references."""
        total = 0
        for p in pathlib.Path(self.fallback.root).rglob("*"):
            if p.is_file() and p.name != self.INDEX:
                total += p.stat().st_size
        return total


def node_profile(environ: Optional[Dict[str, str]] = None) -> str:
    """``personal`` (a node on one's own computer: files by reference) or
    ``node`` (it keeps the bytes it is given)."""
    env = environ if environ is not None else os.environ
    return "personal" if env.get("EM_NODE_PROFILE") == "personal" else "node"


def asset_store_from_env(environ: Optional[Dict[str, str]] = None) -> AssetStore:
    """The asset store this process should use, chosen by configuration.

    Precedence, and each step is a deliberate answer to "what did the operator
    actually ask for?":

    1. **S3** (RustFS, any S3-compatible store) when its settings are there — the deployment store, durable and
       outside this process (rule #2). Half-configured **refuses to start**.
    2. `EM_ASSET_DIR` — a directory. Honest for one instance, wrong for replicas.
    3. nothing — in-memory, which dies with the process. Loudly wrong for a
       deployment, which is why `/v1/health` reports which one is in use.
    """
    env = environ if environ is not None else os.environ
    if node_profile(env) == "personal" and env.get("EM_PERSONAL_ROOT"):
        # N2 · a personal node references the tree; what is uploaded from
        # elsewhere stays beside it
        fallback_dir = env.get("EM_ASSET_DIR") or os.path.join(
            env.get("EM_SNAPSHOT_DIR") or ".", "assets")
        return ReferenceAssetStore(env["EM_PERSONAL_ROOT"], DirectoryAssetStore(fallback_dir))
    s3 = _s3_settings(env)
    if s3:
        store = S3AssetStore(endpoint=s3["endpoint"], access_key=s3["access_key"],
                             secret_key=s3["secret_key"], bucket=s3["bucket"],
                             secure=s3["secure"])
        require_private_bucket(store, env)
        return store
    directory = env.get("EM_ASSET_DIR")
    if directory:
        return DirectoryAssetStore(directory)
    return InMemoryAssetStore()


REQUIRE_PRIVATE_ENV = "EM_REQUIRE_PRIVATE_BUCKET"

_privacy_log = logging.getLogger("stratigraph.assets")


def require_private_bucket(store: "S3AssetStore",
                           environ: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """Measure the bucket at start, say it, and refuse to start when asked to.

    The bucket is private by rule (MICRO-DTC3, decision 6 of the first study):
    no anonymous reading, no anonymous listing, only the node's credentials (and
    Cantaloupe's, read-only). The node does not WRITE a policy on somebody
    else's store; it checks. A bucket a stranger can read or list is said in
    the log (an ERROR) and in `/v1/admin/storage`; with
    `EM_REQUIRE_PRIVATE_BUCKET=1` the process does not start — and «could not
    tell» counts as «not private» then: in doubt, refuse.
    """
    env = environ if environ is not None else os.environ
    said = store.check_private()
    required = (env.get(REQUIRE_PRIVATE_ENV) or "").strip().lower() in ("1", "true", "yes", "on")
    said["required"] = required
    where = f"bucket '{store.bucket}' at {store.endpoint}"
    if said.get("private") is True:
        _privacy_log.info("the %s is private: %s", where, said["detail"])
        return said
    what = ("could not be measured" if said.get("private") is None
            else "is NOT private — a stranger without a key can "
            + " and ".join(w for w, v in (("read an object", said.get("anonymous_read")),
                                         ("list it", said.get("anonymous_list"))) if v))
    if required:
        raise RuntimeError(
            f"the {where} {what} ({said['detail']}), and {REQUIRE_PRIVATE_ENV}=1: "
            f"StratiGraph Server will not start. Remove the anonymous policy from "
            f"the bucket (deploy/openshift/README.md, «The bucket is private»), "
            f"or unset {REQUIRE_PRIVATE_ENV} to start and be told instead.")
    _privacy_log.error("the %s %s (%s). Every byte this node keeps would be "
                       "readable without passing the gate. Set %s=1 to refuse "
                       "to start on it.", where, what, said["detail"],
                       REQUIRE_PRIVATE_ENV)
    return said


#: This process's asset store. Built at import, like the snapshot one, so a
#: misconfiguration fails when the process starts rather than at the first upload.
ASSET_STORE: AssetStore = asset_store_from_env()

_HEX = set("0123456789abcdef")


def asset_ref_valid(ref: str) -> bool:
    """Is this a reference this store could ever have minted?

    Checked before touching the store: a reference comes from a URL, and a
    directory-backed implementation that took an arbitrary string would be one
    `../` away from reading somebody else's file. Content-addressing makes the
    check trivial — a valid reference has exactly one shape.
    """
    prefix, _, digest = str(ref).partition(":")
    return (prefix == DIGEST_PREFIX and len(digest) == 64
            and all(c in _HEX for c in digest.lower()))


def describe(store: AssetStore) -> str:
    if isinstance(store, S3AssetStore):
        # the bucket and the host, never the key: `/v1/health` is public enough
        # that a credential printed there is a credential in a screenshot.
        # `s3`, not a vendor's name: the node cannot tell which S3 answers,
        # and the node console reads exactly this word (`storage.js`).
        return f"s3 ({store.endpoint}, bucket {store.bucket})"
    return {
        "InMemoryAssetStore": "memory (not durable — dies with the process)",
        "DirectoryAssetStore": "directory (local only — not for replicas)",
        "ReferenceAssetStore": (f"personal: files by reference in {getattr(store, 'root', '?')} "
                                f"— the node keeps no copy; keep the folders on a backed-up disk"),
    }.get(type(store).__name__, type(store).__name__)


# ── how much room is left for the files (MICRO «un solo posto per fare coppia»,
#    28 Dec 2026) ──────────────────────────────────────────────────────────────
#
# Before a field node takes a whole room — photographs, models, several GB — the
# page says how much room there is on the other side. The other node measures
# ITS OWN disk and says it in the answer to a knock (`POST /v1/sync/ask` with
# `space: true`); nobody guesses the disk of somebody else.
#
# A directory store is a disk this process sees: measured. A bucket is not: S3
# has no «free space», and the disk behind it belongs to another container — so
# the answer is «not known», with the reason, unless the operator declares a
# path on the same disk (`EM_ASSET_DISK`), the ordinary case of a field node
# whose object store and server share one SSD.

#: a path, visible to this process, on the same disk as the bucket's data
ASSET_DISK_ENV = "EM_ASSET_DISK"


def _measured(path: "str | os.PathLike[str]", where: str) -> Dict[str, Any]:
    import shutil
    try:
        usage = shutil.disk_usage(path)
    except OSError as exc:
        return {"known": False, "where": where,
                "why": f"the disk at {path} could not be measured ({exc})"}
    return {"known": True, "where": where, "free": int(usage.free), "total": int(usage.total),
            "why": ""}


def room_left(store: Optional["AssetStore"] = None,
              environ: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """`{known, where, free, total, why}` for the place this node keeps files.

    `where` is `disk` (a directory store, or the personal node's fallback),
    `declared disk` (a bucket, measured at `EM_ASSET_DISK`), `bucket` or
    `memory`. When `known` is false, `why` says why in a sentence — the page
    shows it instead of a number it does not have."""
    env = environ if environ is not None else os.environ
    store = store if store is not None else ASSET_STORE
    if isinstance(store, ReferenceAssetStore):
        return _measured(store.fallback.root, "disk")
    if isinstance(store, DirectoryAssetStore):
        return _measured(store.root, "disk")
    if isinstance(store, S3AssetStore):
        declared = (env.get(ASSET_DISK_ENV) or "").strip()
        if declared:
            return _measured(declared, "declared disk")
        return {"known": False, "where": "bucket",
                "why": (f"the files go to the bucket «{store.bucket}», and a bucket does not say "
                        f"how much room is left: the disk behind it is not visible from this "
                        f"node's server (its operator can declare one, {ASSET_DISK_ENV})")}
    return {"known": False, "where": "memory",
            "why": "this node keeps its files in memory: there is no disk to measure"}
