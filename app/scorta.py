"""LA SCORTA DEL NODO — the node takes StratiGraph's public resources down by
itself, keeps them, and serves them (MICRO of E.D., 23–24 Dec 2026; the other
half is EMStudio's MICRO-PT110).

On the web the training paths do not download: they are there, because one is
online. On a node they are not, unless the node took them: measured on 23 Dec,
from the web page the paths did not open AT ALL — opening and checking went
through the desktop's bridge, and GitHub's release files cannot be read by a
page (no CORS headers). And `GET /v1/vocab/installed` answered `installed: 0`
while the catalogue knew 2: the door was there, the shelf was empty.

**ONE LIST.** What enters is said by `scorta.json`, which lives in EMStudio
(`docs/scorta.json`, written by PT110) and is copied here by `sync-scorta.sh`
(`app/vendor/scorta/scorta.json`); the node refreshes its copy from the network
(`EM_SCORTA_LIST_URL`) and never writes one of its own. Every address the node
downloads comes from that list — never from a request's body.

**THE DOORS** (public reads, as the vocabularies of tiers A and B; the write to
the node's managers):

* ``GET  /v1/training/catalog`` — em-training's ``catalogo.json`` with each
  ``url`` pointing at THIS node, plus ``taken_at``, ``source: "node"`` and, per
  path, ``newer`` when the network has another release;
* ``GET  /v1/training/<id>.emtraining`` — the package, byte for byte;
* ``POST /v1/training/open`` and ``/v1/training/check`` — EMStudio's engine
  (``app/vendor/training/em_training.py``, taken as it is) with ``resolve``
  (this store) and NO ``fetch``: ``{url}`` is answered ``403 url_not_served``,
  because a door that takes an address and goes to get it is a door that, from
  inside the node's network, reaches places the caller from outside would not;
* ``GET  /v1/scorta`` — what there is, version, weight, date of the copy, what
  the network has that is newer and, above all, WHAT DID NOT ARRIVE AND WHY;
* ``POST /v1/admin/scorta/update`` — the manager updates it by hand, one item too.

Every JSON answer of ``/v1/training/*`` carries ``engine``: EMStudio's page tells
a node that serves the contract from an older one by that word (a 404 without
it is «an old node»).

**HOW IT FILLS.** In the background, never in the middle of the start: the node
starts without a network, with the copy it has (the image's, `seed/`, from its
first start). ``EM_NODE_KIND=field`` takes everything by default — at the start
and at every return of the network; ``institutional`` the same, kept fresh;
another kind only when the manager asks (``EM_SCORTA_AUTO`` overrides). An
interrupted download resumes (``Range``); the sha256 is checked BEFORE the copy
replaces the old one, and the old one stays until then. The disk is looked at
before it is filled: a reserve stays free (``EM_SCORTA_RESERVE_MB``, at least a
tenth of the disk) because the field's photographs and models always come
first — the store is a service, the excavation's data are the work.

**NEVER**: tier C vocabularies (they do not leave the node and are not
downloaded), private repositories (em-academy, the teacher's notes, the
solutions), anything under embargo, an item whose list entry says
``travels: false``.
"""
from __future__ import annotations

import asyncio
import datetime as _dt
import hashlib
import http.client
import importlib.util
import json
import logging
import os
import re
import shutil
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from fastapi import APIRouter, Body, HTTPException, Request, Response
from fastapi.responses import JSONResponse

from . import auth as auth_module
from . import node_kind
from . import operators as ops

log = logging.getLogger("stratigraph.scorta")

_APP = Path(__file__).resolve().parent
VENDOR_LIST = _APP / "vendor" / "scorta" / "scorta.json"
SEED = _APP / "vendor" / "scorta" / "seed"
ENGINE_FILE = _APP / "vendor" / "training" / "em_training.py"

#: where the node refreshes its copy of the list (EMStudio's `docs/scorta.json`)
DEFAULT_LIST_URL = "https://raw.githubusercontent.com/ExtendedMatrix/EMStudio/main/docs/scorta.json"
TRAVELLING_TIERS = ("A", "B")
#: what never enters, whatever a list says (the list says it too: belt and braces)
NEVER = ("em-academy", "soluzione", "teacher", "docente")
_ITEM_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,60}(:[A-Za-z0-9][A-Za-z0-9._-]{0,80})?$")
_PID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}$")
_CHUNK = 64 * 1024
UA = "stratigraph-server-scorta"


# ── the engine, taken as it is ──────────────────────────────────────────────

def _load_engine():
    spec = importlib.util.spec_from_file_location("em_training", ENGINE_FILE)
    mod = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("em_training", mod)
    spec.loader.exec_module(mod)          # type: ignore[union-attr]
    return mod


engine = _load_engine()
ENGINE_VERSION: str = engine.ENGINE_VERSION


# ── where the store lives, and its state ───────────────────────────────────

def store_dir() -> Path:
    env = (os.environ.get("EM_SCORTA_DIR") or "").strip()
    if env:
        return Path(env).expanduser()
    if Path("/srv/em-data").is_dir() and os.access("/srv/em-data", os.W_OK):
        return Path("/srv/em-data/scorta")
    return Path.home() / ".stratigraph" / "scorta"


def _now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat()


def _read_json(p: Path, default: Any = None) -> Any:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write_json(p: Path, obj: Any) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)


_state_lock = threading.Lock()


def _state_path() -> Path:
    return store_dir() / "state.json"


def load_state() -> Dict[str, Any]:
    st = _read_json(_state_path(), {}) or {}
    st.setdefault("items", {})
    st.setdefault("missing", {})
    st.setdefault("online", {})
    return st


def _save_state(st: Dict[str, Any]) -> None:
    with _state_lock:
        _write_json(_state_path(), st)


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(_CHUNK), b""):
            h.update(b)
    return h.hexdigest()


# ── the list ────────────────────────────────────────────────────────────────

def the_list() -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """``(list, where)``: the node's copy (refreshed from the network) when it
    is at least as recent as the image's, else the image's."""
    vend = _read_json(VENDOR_LIST, {}) or {}
    copy = _read_json(store_dir() / "scorta.json")
    if (isinstance(copy, dict) and copy.get("format") == vend.get("format")
            and str(copy.get("written") or "") >= str(vend.get("written") or "")):
        meta = _read_json(store_dir() / "scorta.meta.json", {}) or {}
        return copy, {"source": "online", "written": copy.get("written"),
                      "taken_at": meta.get("taken_at"), "url": meta.get("url")}
    return vend, {"source": "image", "written": vend.get("written"), "taken_at": None,
                  "url": None}


def _list_url() -> str:
    v = os.environ.get("EM_SCORTA_LIST_URL")
    return DEFAULT_LIST_URL if v is None else v.strip()


# ── the downloads ───────────────────────────────────────────────────────────

class Gap(Exception):
    """Something that did not arrive, with its reason: ``code`` for programs,
    the message for people."""

    def __init__(self, code: str, why: str):
        super().__init__(why)
        self.code = code


def _check_address(url: str) -> str:
    u = urllib.parse.urlparse(url or "")
    if u.scheme not in ("https", "http") or not u.netloc:
        raise Gap("bad_address", f"«{(url or '')[:80]}» is not an address the store downloads (http/https)")
    return url


def _open(url: str, headers: Optional[Dict[str, str]] = None, timeout: float = 60.0):
    req = urllib.request.Request(_check_address(url), headers={"User-Agent": UA, **(headers or {})})
    return urllib.request.urlopen(req, timeout=timeout)


def _why_net(exc: BaseException, url: str) -> Gap:
    if isinstance(exc, urllib.error.HTTPError):
        return Gap("not_found" if exc.code == 404 else "http_error",
                   f"{url} answered {exc.code} {exc.reason}")
    reason = getattr(exc, "reason", None) or exc
    return Gap("unreachable", f"{url} not reachable: {reason}")


def fetch_json(url: str, timeout: float = 30.0) -> Any:
    try:
        with _open(url, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except Gap:
        raise
    except ValueError as exc:
        raise Gap("bad_catalogue", f"{url}: not JSON ({exc})")
    except (OSError, urllib.error.URLError) as exc:
        raise _why_net(exc, url)


def reserve_bytes(total: int) -> int:
    try:
        mb = int(os.environ.get("EM_SCORTA_RESERVE_MB", "2048"))
    except ValueError:
        mb = 2048
    return max(mb * 1024 * 1024, total // 10)


def room_for(need: int, where: Path) -> None:
    """The disk looked at BEFORE it is filled: what stays free is for the
    field's photographs and models, which always come first."""
    where.mkdir(parents=True, exist_ok=True)
    du = shutil.disk_usage(where)
    keep = reserve_bytes(du.total)
    if du.free - max(need, 0) < keep:
        raise Gap("no_room", f"no room: it needs {need} bytes, {du.free} are free and "
                             f"{keep} stay free for the field's photographs and models")


def download(url: str, dest: Path, *, sha256: Optional[str] = None,
             expect_bytes: Optional[int] = None) -> Path:
    """``url`` → ``dest``, resumed when interrupted, checked before it replaces.

    The bytes go to ``.partial/<name>.part``; an interrupted transfer leaves the
    part there and the next call asks only for the rest (``Range``). When the
    whole is there its sha256 is checked: a mismatch removes the part (it would
    resume a wrong file) and raises — and ``dest``, the old copy, is untouched.
    Only a verified file is moved onto ``dest`` (``os.replace``)."""
    part_dir = store_dir() / ".partial"
    part_dir.mkdir(parents=True, exist_ok=True)
    part = part_dir / (dest.name + ".part")
    have = part.stat().st_size if part.exists() else 0
    room_for((expect_bytes or 0) - have, store_dir())
    headers = {"Range": f"bytes={have}-"} if have else {}
    try:
        with _open(url, headers, timeout=120.0) as r:
            status = getattr(r, "status", 200)
            if have and status != 206:
                have = 0                       # the server sent it whole: start over
            total = r.headers.get("Content-Length")
            if total and not expect_bytes:
                room_for(int(total), store_dir())
            with open(part, "ab" if have else "wb") as f:
                while True:
                    b = r.read(_CHUNK)
                    if not b:
                        break
                    f.write(b)
            if total is not None and part.stat().st_size < have + int(total):
                raise Gap("interrupted", f"{url}: interrupted at {part.stat().st_size} bytes "
                                         "(the part is kept: the next update resumes it)")
    except urllib.error.HTTPError as exc:
        if exc.code == 416 and have:           # nothing left to ask: the part is whole
            pass
        else:
            raise _why_net(exc, url)
    except Gap:
        raise
    except (OSError, urllib.error.URLError, http.client.HTTPException) as exc:
        raise Gap("interrupted" if part.exists() and part.stat().st_size else "unreachable",
                  f"{url}: {getattr(exc, 'reason', None) or exc}"
                  + (f" (kept {part.stat().st_size} bytes: the next update resumes)"
                     if part.exists() and part.stat().st_size else ""))
    got = sha256_file(part)
    if sha256 and got != sha256:
        part.unlink(missing_ok=True)
        raise Gap("sha256_mismatch", f"{url}: sha256 {got[:12]}… is not the catalogue's "
                                     f"{sha256[:12]}… — not taken; the old copy stays")
    dest.parent.mkdir(parents=True, exist_ok=True)
    os.replace(part, dest)
    return dest


# ── the image's copy, on the first start ────────────────────────────────────

def seed_if_empty() -> Dict[str, Any]:
    """The paths and the vocabularies of the day of the build, from the image
    (``app/vendor/scorta/seed``), when the store has none: no network needed."""
    did: Dict[str, Any] = {}
    if os.environ.get("EM_SCORTA_SEED", "1") == "0":
        return did
    seed_meta = _read_json(SEED / "seed.json", {}) or {}
    taken = seed_meta.get("taken_at") or _now()
    tdir = store_dir() / "training"
    if not (tdir / "catalogo.json").is_file() and (SEED / "training" / "catalogo.json").is_file():
        cat = _read_json(SEED / "training" / "catalogo.json", {}) or {}
        tdir.mkdir(parents=True, exist_ok=True)
        st = load_state()
        for p in cat.get("paths") or []:
            src = SEED / "training" / f"{p['id']}.emtraining"
            if src.is_file() and sha256_file(src) == p.get("sha256"):
                shutil.copyfile(src, tdir / src.name)
                st["items"][f"training:{p['id']}"] = {
                    "kind": "training", "version": p.get("release"), "sha256": p.get("sha256"),
                    "bytes": src.stat().st_size, "taken_at": taken, "from": "image"}
        _write_json(tdir / "catalogo.json", cat)
        _save_state(st)
        did["training"] = [p["id"] for p in cat.get("paths") or []]
    vcat = _read_json(SEED / "vocabularies" / "catalog.json", {}) or {}
    # The vocabularies go into the machine's vocabulary folder, which on a
    # desktop is shared by every EM tool: the image's copy is laid there only
    # on a node that fills by itself (field, institutional) — never on a
    # developer's Mac that just started the server (measured, 24 Dec 2026).
    if vcat.get("packages") and auto_enabled():
        try:
            from . import vocabularies as V
            P = V._packages()
            have = {(r.get("id"), str(r.get("version"))) for r in V._rows(P)}
            st = load_state()
            for p in vcat["packages"]:
                if p.get("tier") not in TRAVELLING_TIERS or (p["id"], str(p["version"])) in have:
                    continue
                P.vocab_install(SEED / "vocabularies" / p["url"])
                st["items"][f"vocabularies:{p['id']}"] = {
                    "kind": "vocabularies", "version": p.get("version"), "sha256": p.get("sha256"),
                    "bytes": (SEED / "vocabularies" / p["url"]).stat().st_size,
                    "tier": p.get("tier"), "taken_at": taken, "from": "image"}
                did.setdefault("vocabularies", []).append(p["id"])
            _save_state(st)
        except Exception as exc:          # noqa: BLE001 — said, never fatal
            log.warning("scorta: the image's vocabularies not installed: %s", exc)
    return did


# ── the fillers, one per kind ──────────────────────────────────────────────

def _miss(st, key: str, kind: str, gap: Gap, keeps: Optional[str] = None) -> None:
    st["missing"][key] = {"kind": kind, "code": gap.code, "why": str(gap), "at": _now(),
                          **({"keeps": keeps} if keeps else {})}


def _ok(st, key: str) -> None:
    st["missing"].pop(key, None)


def _fill_training(item: Dict[str, Any], st: Dict[str, Any], only_pid: Optional[str]) -> None:
    tdir = store_dir() / "training"
    local = _read_json(tdir / "catalogo.json", {"paths": []}) or {"paths": []}
    by_id = {p["id"]: p for p in local.get("paths") or [] if isinstance(p, dict) and p.get("id")}
    try:
        online = fetch_json(item["catalogue"])
        paths = online.get("paths") if isinstance(online, dict) else None
        if not isinstance(paths, list):
            raise Gap("bad_catalogue", f"{item['catalogue']}: no `paths`")
    except Gap as gap:
        _miss(st, "training", "training", gap,
              keeps=(f"the copy of {len(by_id)} path(s) already here" if by_id else None))
        return
    _ok(st, "training")
    for p in paths:
        pid = str(p.get("id") or "")
        if not _PID_RE.match(pid) or (only_pid and pid != only_pid):
            continue
        key = f"training:{pid}"
        if any(w in pid.lower() for w in NEVER):
            st.setdefault("excluded", {})[key] = "a private path: never in the store"
            continue
        st["online"][key] = {"release": p.get("release"), "sha256": p.get("sha256")}
        f = tdir / f"{pid}.emtraining"
        old = by_id.get(pid)
        if old and old.get("sha256") == p.get("sha256") and f.is_file() and sha256_file(f) == p.get("sha256"):
            by_id[pid] = p
            st["items"].setdefault(key, {})["checked_at"] = _now()
            _ok(st, key)
            continue
        if not p.get("sha256"):
            _miss(st, key, "training", Gap("no_sha256", f"{pid}: the catalogue gives no sha256 — not taken"))
            continue
        try:
            download(p.get("url") or "", f, sha256=p["sha256"])
        except Gap as gap:
            _miss(st, key, "training", gap,
                  keeps=(f"release {old.get('release')}" if old and f.is_file() else None))
            continue
        by_id[pid] = p
        st["items"][key] = {"kind": "training", "version": p.get("release"), "sha256": p["sha256"],
                            "bytes": f.stat().st_size, "taken_at": _now(), "from": p.get("url")}
        _ok(st, key)
    _write_json(tdir / "catalogo.json", {**{k: v for k, v in (online or {}).items() if k != "paths"},
                                         "paths": [by_id[k] for k in sorted(by_id)]})


def _fill_vocabularies(item: Dict[str, Any], st: Dict[str, Any], only_id: Optional[str]) -> None:
    from . import vocabularies as V
    P = V._packages()
    url = item["catalogue"]
    try:
        cat = fetch_json(url)
        pkgs = cat.get("packages") if isinstance(cat, dict) else None
        if not isinstance(pkgs, list):
            raise Gap("bad_catalogue", f"{url}: no `packages`")
    except Gap as gap:
        n = len(V._travelling(V._rows(P)))
        _miss(st, "vocabularies", "vocabularies", gap,
              keeps=(f"the {n} package(s) already installed" if n else None))
        return
    _ok(st, "vocabularies")
    have = {(r.get("id"), str(r.get("version"))) for r in V._rows(P)}
    vdir = store_dir() / "vocabularies"
    for p in pkgs:
        vid = str(p.get("id") or "")
        if not vid or (only_id and vid != only_id):
            continue
        key = f"vocabularies:{vid}"
        if p.get("tier") not in TRAVELLING_TIERS:
            st.setdefault("excluded", {})[key] = (f"tier {p.get('tier')}: it does not leave the node "
                                                  "it belongs to and is not downloaded")
            continue
        st["online"][key] = {"release": p.get("version"), "sha256": p.get("sha256")}
        if (vid, str(p.get("version"))) in have:
            st["items"].setdefault(key, {})["checked_at"] = _now()
            _ok(st, key)
            continue
        purl = urllib.parse.urljoin(url, str(p.get("url") or ""))
        name = os.path.basename(urllib.parse.urlparse(purl).path) or f"{vid}.emvocab.zip"
        try:
            if not p.get("sha256"):
                raise Gap("no_sha256", f"{vid}: the catalogue gives no sha256 — not taken")
            f = download(purl, vdir / name, sha256=p["sha256"], expect_bytes=p.get("bytes"))
            P.vocab_install(f)
        except Gap as gap:
            _miss(st, key, "vocabularies", gap)
            continue
        except (P.PackageError, OSError) as exc:
            _miss(st, key, "vocabularies", Gap("not_installed", f"{vid}: {exc}"))
            continue
        st["items"][key] = {"kind": "vocabularies", "version": p.get("version"), "sha256": p["sha256"],
                            "bytes": f.stat().st_size, "tier": p.get("tier"), "taken_at": _now(),
                            "from": purl}
        _ok(st, key)


FILLERS: Dict[str, Callable[[Dict[str, Any], Dict[str, Any], Optional[str]], None]] = {
    "training": _fill_training,
    "vocabularies": _fill_vocabularies,
}


def _refresh_list(st: Dict[str, Any]) -> None:
    url = _list_url()
    if not url:
        st["missing"].pop("list", None)
        return
    try:
        got = fetch_json(url)
        vend = _read_json(VENDOR_LIST, {}) or {}
        if not isinstance(got, dict) or got.get("format") != vend.get("format") or not isinstance(got.get("items"), list):
            raise Gap("bad_catalogue", f"{url}: not a scorta.json of format {vend.get('format')}")
        _write_json(store_dir() / "scorta.json", got)
        _write_json(store_dir() / "scorta.meta.json", {"taken_at": _now(), "url": url})
        st["missing"].pop("list", None)
    except Gap as gap:
        _miss(st, "list", "list", gap, keeps="the image's copy of the list")


_run_lock = threading.Lock()
RUNNING: Dict[str, Any] = {}


def update(only: Optional[str] = None) -> Dict[str, Any]:
    """One round: the list refreshed, then each item in the list's order.
    ``only`` is an item of the list (``training``, ``vocabularies``) or one entry
    of it (``training:<id>``, ``vocabularies:<id>``) — never an address."""
    if only is not None and not _ITEM_RE.match(only):
        raise Gap("bad_item", f"«{str(only)[:80]}» is not an item of the store")
    if not _run_lock.acquire(blocking=False):
        raise Gap("running", "an update is already running")
    try:
        RUNNING.update({"since": _now(), "only": only})
        store_dir().mkdir(parents=True, exist_ok=True)
        st = load_state()
        _refresh_list(st)
        lst, _ = the_list()
        want_kind, _, want_one = (only or "").partition(":")
        items = {i.get("id"): i for i in lst.get("items") or [] if isinstance(i, dict)}
        if want_kind and want_kind not in items:
            raise Gap("bad_item", f"«{want_kind}» is not in the list")
        order = [i for i in lst.get("order") or [] if i in items] + \
                [i for i in items if i not in (lst.get("order") or [])]
        for iid in order:
            item = items[iid]
            if want_kind and iid != want_kind:
                continue
            if item.get("travels") is False:
                continue
            fill = FILLERS.get(str(item.get("kind")))
            if fill is None or item.get("state") != "built":
                continue
            try:
                fill(item, st, want_one or None)
            except Gap as gap:
                _miss(st, iid, str(item.get("kind")), gap)
            except Exception as exc:     # noqa: BLE001 — said in the store, never fatal
                log.exception("scorta: %s", iid)
                _miss(st, iid, str(item.get("kind")), Gap("error", f"{type(exc).__name__}: {exc}"))
        st["taken_at"] = _now()
        _save_state(st)
        return report()
    finally:
        RUNNING.clear()
        _run_lock.release()


# ── what there is, and what is not ──────────────────────────────────────────

def _phrasebook() -> Optional[Dict[str, Any]]:
    f = _APP / "vendor" / "phrasebook" / "tools.json"
    told = _read_json(f)
    if not isinstance(told, dict):
        return None
    return {"id": "phrasebook", "kind": "phrasebook", "version": told.get("phrasebook_version"),
            "sha256": told.get("digest"), "bytes": f.stat().st_size, "taken_at": None,
            "state": "ok", "from": "image"}


def report() -> Dict[str, Any]:
    st = load_state()
    lst, where = the_list()
    items: List[Dict[str, Any]] = []
    tdir = store_dir() / "training"
    local = _read_json(tdir / "catalogo.json", {"paths": []}) or {"paths": []}
    for p in local.get("paths") or []:
        key = f"training:{p['id']}"
        f = tdir / f"{p['id']}.emtraining"
        meta = st["items"].get(key, {})
        row = {"id": key, "kind": "training", "version": p.get("release"),
               "bytes": f.stat().st_size if f.is_file() else 0, "sha256": p.get("sha256"),
               "taken_at": meta.get("taken_at"), "checked_at": meta.get("checked_at"),
               "from": meta.get("from"), "state": "ok" if f.is_file() else "missing"}
        on = st["online"].get(key)
        if on and on.get("sha256") and on["sha256"] != p.get("sha256"):
            row["newer"] = on
        items.append(row)
    try:
        from . import vocabularies as V
        P = V._packages()
        sizes = {}
        for folder, m in V._scan(P):
            src = folder / str((m.get("source") or {}).get("file") or "")
            if src.is_file():
                sizes[(m.get("id"), str(m.get("version")))] = src.stat().st_size
        for r in V._travelling(V._rows(P)):
            key = f"vocabularies:{r['id']}"
            meta = st["items"].get(key, {})
            row = {"id": key, "kind": "vocabularies", "version": r.get("version"),
                   "bytes": meta.get("bytes") or sizes.get((r.get("id"), str(r.get("version")))),
                   "sha256": r.get("sha256"), "tier": r.get("tier"),
                   "taken_at": meta.get("taken_at"), "checked_at": meta.get("checked_at"),
                   "from": meta.get("from") or "installed here before the store", "state": "ok"}
            on = st["online"].get(key)
            if on and on.get("release") and str(on["release"]) != str(r.get("version")):
                row["newer"] = on
            items.append(row)
    except HTTPException:
        pass
    pb = _phrasebook()
    if pb:
        items.append(pb)
    missing = [{"id": k, **v} for k, v in sorted(st["missing"].items())]
    # what the list names and the node does not take yet: said, not silent
    elsewhere = []
    for it in lst.get("items") or []:
        iid, state = it.get("id"), it.get("state")
        if state == "built" and (str(it.get("kind")) in FILLERS or iid == "phrasebook"):
            continue
        if state == "outside":
            elsewhere.append({"id": iid, "kind": it.get("kind"),
                              "why": it.get("note") or "on its own road, not in this store"})
            continue
        route = it.get("node_route") or {}
        missing.append({"id": iid, "kind": it.get("kind"), "code": "not_built",
                        "why": ("the list names it, the node does not take it yet"
                                + (f" (route designed: {'; '.join(f'{k} {v}' for k, v in route.items())})" if route else "")),
                        "bytes": it.get("bytes")})
    du = None
    try:
        store_dir().mkdir(parents=True, exist_ok=True)
        u = shutil.disk_usage(store_dir())
        du = {"free": u.free, "total": u.total, "reserve": reserve_bytes(u.total)}
    except OSError:
        pass
    return {"ok": True, "engine": ENGINE_VERSION, "list": "scorta.json",
            "list_copy": where, "node_kind": node_kind.kind(), "auto": auto_enabled(),
            "running": dict(RUNNING) or None, "taken_at": st.get("taken_at"),
            "items": items, "missing": missing,
            "excluded": [{"id": k, "why": v} for k, v in sorted((st.get("excluded") or {}).items())]
            + [{"id": n, "why": "never enters the store"} for it in lst.get("items") or []
               for n in it.get("never") or []],
            "elsewhere": elsewhere, "order": lst.get("order") or [], "space": du}


# ── the background: never in the middle of the start ───────────────────────

def auto_enabled() -> bool:
    v = (os.environ.get("EM_SCORTA_AUTO") or "").strip()
    if v in ("0", "1"):
        return v == "1"
    return node_kind.kind() in ("field", "institutional")


def _online(url: str) -> bool:
    try:
        with _open(url, timeout=8.0) as r:
            r.read(1)
        return True
    except Exception:                    # noqa: BLE001
        return False


def _env_float(name: str, default: float) -> float:
    """An empty or wrong value keeps the default: a ``float("")`` here would
    kill the background task without a word (measured, 25 Dec 2026)."""
    try:
        v = float((os.environ.get(name) or "").strip() or default)
    except ValueError:
        log.warning("scorta: %s=%r is not a number: %s kept", name, os.environ.get(name), default)
        return default
    return v if v > 0 else default


async def loop() -> None:
    """Seed from the image, then (field and institutional nodes) fill at once,
    at every return of the network, and again when the copy is older than
    ``EM_SCORTA_FRESH_H`` (institutional 6 h, field 24 h)."""
    try:
        await asyncio.to_thread(seed_if_empty)
    except Exception as exc:              # noqa: BLE001
        log.warning("scorta: the image's copy not laid out: %s", exc)
    if not auto_enabled():
        return
    probe = _env_float("EM_SCORTA_PROBE_S", 300.0)
    fresh_h = _env_float("EM_SCORTA_FRESH_H",
                         6.0 if node_kind.kind() == "institutional" else 24.0)
    was_up: Optional[bool] = None
    last = 0.0
    while True:
        lst, _ = the_list()
        cat = next((i.get("catalogue") for i in lst.get("items") or [] if i.get("id") == "training"), None)
        up = await asyncio.to_thread(_online, cat or DEFAULT_LIST_URL)
        due = (was_up is None) or (up and not was_up) or (up and time.time() - last > fresh_h * 3600)
        if up and due:
            try:
                await asyncio.to_thread(update)
                last = time.time()
                log.info("scorta: updated")
            except Gap as gap:
                log.info("scorta: %s", gap)
            except Exception as exc:      # noqa: BLE001
                log.warning("scorta: the round failed: %s", exc)
        elif was_up is None and not up:
            st = load_state()
            _miss(st, "network", "network", Gap("offline", "no network at the start: the node serves the copy it has"))
            _save_state(st)
        if up:
            st = load_state()
            if st["missing"].pop("network", None) is not None:
                _save_state(st)
        was_up = up
        await asyncio.sleep(probe)


# ── the doors ──────────────────────────────────────────────────────────────

def _catalogue_here() -> Dict[str, Any]:
    return _read_json(store_dir() / "training" / "catalogo.json", {"paths": []}) or {"paths": []}


def resolve(pid: str) -> Optional[Tuple[bytes, str]]:
    """A path of THIS store by its id → ``(bytes, sha256)``; never an address."""
    if not _PID_RE.match(pid or ""):
        return None
    e = engine.entry_of(_catalogue_here(), pid)
    f = store_dir() / "training" / f"{pid}.emtraining"
    if not e or not f.is_file():
        return None
    return f.read_bytes(), e.get("sha256")


def _engine_json(status: int, body: Dict[str, Any]) -> JSONResponse:
    body.setdefault("engine", ENGINE_VERSION)
    return JSONResponse(body, status_code=status)


#: The routes, declared here and MOUNTED by `main` on its own routers, as
#: `app/vocabularies.py` does (an included router is one opaque entry for the
#: `/docs` lock and the README's table).
_ROUTES: List[Tuple[str, str, str, Dict[str, Any], Any]] = []


class _Declare:
    def __init__(self, where: str):
        self.where = where

    def _add(self, method: str, path: str, kw: Dict[str, Any]):
        def deco(fn):
            kw.setdefault("tags", ["training"])
            _ROUTES.append((self.where, method, path, kw, fn))
            return fn
        return deco

    def get(self, path: str, **kw):
        return self._add("GET", path, kw)

    def post(self, path: str, **kw):
        return self._add("POST", path, kw)


public = _Declare("public")
operated = _Declare("token")


def _public_base() -> str:
    try:
        from .handoff import public_base
        return (public_base() or "").rstrip("/")
    except Exception:                     # noqa: BLE001
        return ""


@public.get("/training/catalog",
            summary="The training paths this node keeps (em-training's catalogue, served by the node)",
            responses={200: {"description": "`{paths: [{id, title, em, lessons, url, sha256, release, "
                             "origin_url, newer?}], taken_at, source: \"node\", engine}`"}})
def training_catalog() -> JSONResponse:
    """em-training's `catalogo.json` as the node holds it: each `url` points at
    THIS node (`/v1/training/<id>.emtraining`; relative when the node has no
    public name), `origin_url` where it was published, `newer` when the network
    has another release that has not arrived. Public, like the vocabularies of
    tiers A and B: the paths are published, and their corrections stay sealed."""
    cat = _catalogue_here()
    st = load_state()
    base = _public_base()
    paths = []
    for e in cat.get("paths") or []:
        if not isinstance(e, dict) or not (store_dir() / "training" / f"{e.get('id')}.emtraining").is_file():
            continue
        e2 = dict(e)
        e2["origin_url"] = e.get("url")
        e2["url"] = (f"{base}/v1/training/{e['id']}.emtraining" if base else f"{e['id']}.emtraining")
        on = st["online"].get(f"training:{e['id']}")
        if on and on.get("sha256") and on["sha256"] != e.get("sha256"):
            e2["newer"] = on
        paths.append(e2)
    taken = max((st["items"].get(f"training:{p['id']}", {}).get("taken_at") or "" for p in paths), default="") or None
    return _engine_json(200, {"paths": paths, "taken_at": taken, "source": "node"})


@public.get("/training/{pid}.emtraining",
            summary="One training package, byte for byte as it was published",
            response_class=Response,
            responses={200: {"content": {"application/zip": {}}},
                       404: {"description": "`{ok: false, code: unknown_id, engine}`"}})
def training_package(pid: str):
    """The `.emtraining` of a path of this node's store — the bytes whose sha256
    the catalogue gives. A 404 carries `engine` too: the page tells a node that
    serves the contract from an older one by that word."""
    got = resolve(pid)
    if got is None:
        return _engine_json(404, {"ok": False, "error": f"no path «{pid[:80]}» here", "code": "unknown_id"})
    return Response(content=got[0], media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{pid}.emtraining"'})


async def _engine_answer(path: str, request: Request) -> JSONResponse:
    n = request.headers.get("content-length")
    if n and n.isdigit() and int(n) > engine.MAX_PACKAGE:
        return _engine_json(413, {"ok": False, "error": f"more than {engine.MAX_PACKAGE} bytes",
                                  "code": "too_large"})
    raw = await request.body()
    if len(raw) > engine.MAX_PACKAGE:
        return _engine_json(413, {"ok": False, "error": f"more than {engine.MAX_PACKAGE} bytes",
                                  "code": "too_large"})
    # NO fetch: an address is answered 403 url_not_served by the engine itself
    status, out = await asyncio.to_thread(engine.answer, path, raw, None, resolve)
    return _engine_json(status, out)


_ENGINE_RESPONSES = {
    403: {"description": "`code: url_not_served` — the node opens only its own store's paths"},
    404: {"description": "`code: unknown_id` / `id_not_served`"},
    413: {"description": "a body over 64 MB"},
    422: {"description": "not a package, or `code: sha256_mismatch`"},
}


@public.post("/training/open",
             summary="Read a training package: one of this node's paths ({id}) or one's own (the zip's bytes)",
             responses={200: {"description": "the package read into JSON (EMStudio's engine)"},
                        **_ENGINE_RESPONSES})
async def training_open(request: Request) -> JSONResponse:
    """The bridge's `/training/open`, on the node, with the same engine
    (`app/vendor/training/em_training.py`). The body is `{id, sha256?}` — a path
    of THIS store, both sha256 checked — or the bytes of a package the person
    brings (a zip, up to 64 MB: an upload, not a download). `{url}` is refused
    (403 `url_not_served`): the node never downloads an address it is given."""
    return await _engine_answer("/training/open", request)


@public.post("/training/check",
             summary="Check a step of a lesson on the graph being drawn",
             responses={200: {"description": "the conditions' answer; a sealed step's words only "
                              "for the fact drawn"}, **_ENGINE_RESPONSES})
async def training_check(request: Request) -> JSONResponse:
    """The bridge's `/training/check`: `{doc, conditions, selected}` and, for a
    sealed step, `{sale, bravo}`. The corrections stay sealed: the page sends
    fingerprints and receives only the lesson's words for what was drawn."""
    return await _engine_answer("/training/check", request)


@public.get("/scorta", tags=["meta"],
            summary="The node's store: what there is, of when, how heavy, what is newer, what did not arrive and why",
            responses={200: {"description": "`{items: [{id, kind, version, bytes, sha256, taken_at, state, "
                             "newer?}], missing: [{id, kind, code, why, keeps?}], excluded, elsewhere, "
                             "taken_at, list, list_copy, node_kind, auto, running, space, engine}`"}})
def scorta() -> Dict[str, Any]:
    """What the node keeps of StratiGraph's public resources (`scorta.json`, the
    one list, written in EMStudio): each item with its version, weight, date of
    the copy and what the network has that is newer — and `missing`, what did
    not arrive and why (offline, a sha256 that does not match, no room, not
    built yet). A store that is silent about its holes is a store nobody can
    trust. `excluded` is what never enters (tier C, private repositories)."""
    return report()


def _require_operator(request: Request) -> None:
    principal = auth_module.authenticator.require_token(request)
    if not ops.is_operator(principal):
        raise HTTPException(status_code=403, detail=ops.refusal())


@operated.post("/admin/scorta/update", tags=["node"],
               summary="Update the node's store now, all of it or one item (operators)",
               responses={200: {"description": "the store as `GET /v1/scorta` gives it"},
                          400: {"description": "`id` is not an item of the list (never an address)"},
                          403: {"description": "not an operator of this node"},
                          409: {"description": "an update is already running"}})
def scorta_update(request: Request, body: Optional[Dict[str, Any]] = Body(None)):
    """The manager's «Update»: `{}` for everything, `{id: "training"}` for an
    item, `{id: "training:<path>"}` or `{id: "vocabularies:<id>"}` for one entry.
    What it downloads comes from the list; the body names an item, never an
    address."""
    _require_operator(request)
    only = (body or {}).get("id")
    if only is not None and not isinstance(only, str):
        return JSONResponse({"ok": False, "error": "id: a string"}, status_code=400)
    try:
        return update(only or None)
    except Gap as gap:
        return JSONResponse({"ok": False, "code": gap.code, "error": str(gap)},
                            status_code=409 if gap.code == "running" else 400)


def mount(public_router: APIRouter, token_router: APIRouter) -> None:
    """Add the routes to `main`'s `v1_public` and `v1` (a token)."""
    for where, method, path, kw, fn in _ROUTES:
        router = public_router if where == "public" else token_router
        router.add_api_route(path, fn, methods=[method], **kw)
