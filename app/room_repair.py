"""Repairing a room (MICRO-RIP2, E.D. 25 Dec 2026: «Va implementato strumento di
riparazione del file!»).

The repairer itself is s3Dgraphy's (`s3dgraphy.repair`, MICRO-RIP1): it reads an
em.json from its bytes, says every fault with a stable code, and returns a NEW
document, what it did, what it lost by name and the remnants kept as they were.
This module is the node around it — **rule 1, again: the node transports, the
library decides** what a fault is and what a cure is.

What the node adds is what only the node knows:

* **where the room lives** — its current bytes (the last revision in Postgres
  `documents`, the file in a directory), the earlier revisions that still read,
  the working copy open in memory and the log of its operations;
* **three ways back**, each with its reason when it is not available:

  - ``live`` — the working copy in memory, when it reads by the gate and the
    library finds nothing in it that loses: it is the most recent state there is
    (it holds every operation), written as a new revision;
  - ``replay`` — the last revision that reads, with the operations the log
    recorded after it applied again (`Room.apply`, the library's `apply_op`):
    used only when it is SAFE — the log reaches back to that revision, every
    operation applies or is refused by the library without error, the result
    reads, and it holds every node and edge the damaged file still holds (what
    is not explained by the log came by another path: a merge, an import, a
    header written by hand — and a replay would lose it);
  - ``repair`` — `s3dgraphy.repair.repair` of the current bytes, with the last
    revision that reads passed as ``reference`` (what came after a cut);

* **the gesture**: a preview writes nothing; the application is confirmed by a
  person against the BASIS the preview was made on (the current revision's
  digest, the live copy's instance and revision, the instant) — a room that
  changed meanwhile refuses the confirmation;
* **the embargo**: when a repair lost records that carried rights, the files
  whose rights are no longer what they were stay CLOSED (`RepairBook.held`)
  until a person decides, and the operator sees the list.

The record of every repair (who, when, which method, from which revision to
which, what was done and lost) is kept in the node's `RepairBook`, beside the
rooms' register — `documents` has no column for it, and the document itself is
the study's, not the node's diary (the library already writes the only trace it
writes: a new project version, `was_revision_of` the old id).
"""

from __future__ import annotations

import copy
import hashlib
import json
import logging
import os
import pathlib
import re
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple

log = logging.getLogger("stratigraph.rooms")

#: the three ways back, in the order they are preferred when available
METHODS = ("live", "replay", "repair")

#: how many earlier revisions are looked at, newest first
REVISIONS_LOOKED = 50

#: operations recorded up to this many seconds BEFORE a revision was written are
#: replayed too: the snapshot is serialised a moment before the row's
#: `written_at`, and the library's operations are idempotent — applying again
#: one that is already in is harmless, missing one is a loss.
REPLAY_MARGIN_S = 60

#: The node types and edge types that carry the rights of a file (s3Dgraphy
#: `rights`: `_RIGHTS_EDGES`, `_CHAIN_EDGES`, and the nodes they reach).
RIGHTS_NODE_TYPES = frozenset({"embargo", "license", "author", "authority",
                               "rights", "rights_holder"})
_FALLBACK_EDGES = frozenset({"has_embargo", "has_author", "has_license",
                             "dtc_had_output", "dtc_had_input",
                             "has_linked_resource"})

UNAVAILABLE = (
    "This node's s3Dgraphy has no repairer (`s3dgraphy.repair`, from MICRO-RIP1): "
    "the version pinned for this node ({version}) predates it. The diagnosis and "
    "the repair arrive with the next pin; until then a room that does not read is "
    "brought back from an earlier revision (restore-revision) or from a backup.")


def repairer() -> Any:
    """`s3dgraphy.repair`, or None when the installed s3Dgraphy predates it."""
    try:
        from s3dgraphy import repair as module
    except Exception:  # noqa: BLE001 — an older pin: said by the routes
        return None
    if not callable(getattr(module, "repair", None)):
        return None
    return module


def unavailable_sentence() -> str:
    try:
        import s3dgraphy
        version = getattr(s3dgraphy, "__version__", "?")
    except Exception:  # noqa: BLE001
        version = "?"
    return UNAVAILABLE.format(version=version)


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def serialise(document: Dict[str, Any]) -> bytes:
    """The bytes a store writes for this document — the same call
    `DirectorySnapshotStore.put` and `PostgresSnapshotStore.put` make, so the
    digest of a preview is the digest of the revision it becomes."""
    return json.dumps(document, ensure_ascii=False, indent=1).encode("utf-8")


def sha256(blob: bytes) -> str:
    return hashlib.sha256(blob).hexdigest()


def _rights_edges() -> frozenset:
    try:
        from .digest_index import _READER
        if _READER is not None:
            return frozenset(_READER[3]) | frozenset(_READER[4])
    except Exception:  # noqa: BLE001
        pass
    return _FALLBACK_EDGES


def _norm(value: Any) -> str:
    from .digest_index import _norm as norm
    return norm(value)


# ══════════════════════════════════════════════════════════════════════════
# where the room lives
# ══════════════════════════════════════════════════════════════════════════

def gate_error(document: Any) -> Optional[str]:
    """None when the asset gate reads this document, else the error in one
    sentence. The same walk the gate makes (`rooms._gate_reads`)."""
    from .room_faults import one_sentence
    from .rooms import _gate_reads
    try:
        _gate_reads(document)
        return None
    except Exception as exc:  # noqa: BLE001
        return one_sentence(exc)


def rights_of(document: Any) -> Optional[Dict[str, Dict[str, Any]]]:
    """What the document says about each file it names (digest → rights), by the
    gate's own walk — or None when it will not read."""
    from .digest_index import _scan
    try:
        found = _scan(document)
    except Exception:  # noqa: BLE001
        return None
    return {_norm(k): v for k, v in found.items()}


def current_bytes(store: Any, ref: str) -> Tuple[Optional[bytes], Optional[int], str]:
    """The room's current document AS BYTES — `(bytes, revision, sha256)`.

    The repairer reads bytes, because a document that does not read is exactly
    one that cannot be handed over as a dict. Postgres: the last revision's `raw`.
    A directory: the file. Memory: the dict, serialised (it cannot be damaged in
    its bytes). `(None, None, "")` when the store has nothing for it."""
    raw_at = getattr(store, "raw_at", None)
    if callable(raw_at):
        found = raw_at(ref, None)
        if found is None:
            return None, None, ""
        return bytes(found[0]), int(found[1]), str(found[2])
    path_of = getattr(store, "_path", None)
    if callable(path_of):
        path = pathlib.Path(path_of(ref))
        if not path.is_file():
            return None, None, ""
        blob = path.read_bytes()
        return blob, None, sha256(blob)
    document = store.get(ref)
    if document is None:
        return None, None, ""
    blob = serialise(document)
    return blob, None, sha256(blob)


def _loads(blob: bytes) -> Any:
    return json.loads(blob.decode("utf-8"))


def revisions_that_read(store: Any, ref: str, current: Optional[int]
                        ) -> List[Dict[str, Any]]:
    """The earlier revisions, newest first (at most `REVISIONS_LOOKED`), each
    with whether it reads by the gate. Empty for a store without history."""
    revisions = getattr(store, "revisions", None)
    raw_at = getattr(store, "raw_at", None)
    if not callable(revisions) or not callable(raw_at):
        return []
    rows = sorted(revisions(ref), key=lambda r: int(r["revision"]), reverse=True)
    out: List[Dict[str, Any]] = []
    for row in rows[:REVISIONS_LOOKED + 1]:
        number = int(row["revision"])
        if current is not None and number >= current:
            continue
        entry = {"revision": number, "sha256": row.get("sha256"),
                 "written_at": _iso(row.get("written_at")),
                 "bytes": row.get("bytes"), "reads": False, "error": None}
        try:
            found = raw_at(ref, number)
            error = gate_error(_loads(bytes(found[0]))) if found else "missing"
        except Exception as exc:  # noqa: BLE001
            from .room_faults import one_sentence
            error = one_sentence(exc)
        entry["reads"] = error is None
        entry["error"] = error
        out.append(entry)
    return out


def _iso(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    return str(value)


def _parse_iso(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


# ══════════════════════════════════════════════════════════════════════════
# what a result holds
# ══════════════════════════════════════════════════════════════════════════

def _sections(document: Any) -> Dict[str, Dict[str, Any]]:
    graphs = document.get("graphs") if isinstance(document, dict) else None
    if not isinstance(graphs, dict):
        return {}
    return {str(k): v for k, v in graphs.items() if isinstance(v, dict)}


def inventory(document: Any) -> Dict[str, Dict[str, int]]:
    """Per graph, how many nodes and edges — «what would be saved»."""
    out = {}
    for gid, section in _sections(document).items():
        out[gid] = {"nodes": len([n for n in section.get("nodes") or []
                                  if isinstance(n, dict)]),
                    "edges": len([e for e in section.get("edges") or []
                                  if isinstance(e, dict)])}
    return out


def _ids(document: Any) -> Dict[str, Tuple[set, set]]:
    out = {}
    for gid, section in _sections(document).items():
        nodes = {str(n.get("id")) for n in section.get("nodes") or []
                 if isinstance(n, dict) and n.get("id") is not None}
        edges = {str(e.get("id")) for e in section.get("edges") or []
                 if isinstance(e, dict) and e.get("id") is not None}
        out[gid] = (nodes, edges)
    return out


# ══════════════════════════════════════════════════════════════════════════
# the three ways back
# ══════════════════════════════════════════════════════════════════════════

def _method(name: str, **kw: Any) -> Dict[str, Any]:
    base = {"method": name, "available": False, "why_not": "", "document": None,
            "lost": [], "remnants": [], "actions": [], "pending": [],
            "findings": [], "notes": []}
    base.update(kw)
    return base


def by_live(live: Any, repair_module: Any) -> Dict[str, Any]:
    """The working copy open in memory, when it is sound."""
    if live is None:
        return _method("live", why_not="no working copy of this room is open "
                                       "in this node's memory")
    if live.retired is not None:
        return _method("live", why_not="the working copy in memory was already "
                                       "retired by a repair")
    document = copy.deepcopy(live.document)
    error = gate_error(document)
    if error:
        return _method("live", why_not=f"the working copy in memory does not "
                                       f"read either ({error}): it is the "
                                       f"damaged version, and it will be retired")
    findings = [f for f in repair_module.diagnose(document)
                if f.severity in ("does_not_open", "opens_with_losses")]
    if findings:
        return _method("live", why_not=(
            "the working copy in memory reads, but the repairer finds in it "
            f"{len(findings)} fault(s) that lose data "
            f"({', '.join(sorted({f.code for f in findings}))}): it is not a "
            "sound copy to keep"),
            findings=[f.as_dict() for f in findings])
    return _method("live", available=True, document=document, notes=[
        f"the working copy in memory reads and is sound; it holds every operation "
        f"applied to the room ({live.unsaved} not yet saved)"])


def by_repair(current: Optional[bytes], reference: Optional[bytes],
              repair_module: Any, *, name: str, at: str,
              choices: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    if current is None:
        return _method("repair", why_not="the store holds no document for this room")
    result = repair_module.repair(current, choices=choices or None,
                                  reference=reference, name=name, at=at)
    out = _method("repair",
                  findings=[f.as_dict() for f in result.findings],
                  actions=[a.as_dict() for a in result.actions],
                  lost=[l.as_dict() for l in result.lost],
                  remnants=[r.as_dict() for r in result.remnants],
                  pending=[p.as_dict() for p in result.pending],
                  invalid_signatures=[s.as_dict() for s in result.invalid_signatures],
                  changed=bool(result.changed))
    if result.document is None:
        out["why_not"] = ("the repairer cannot make a document of these bytes "
                          "without a choice: " + "; ".join(
                              f"{p.key} ({'/'.join(p.choices)})"
                              for p in result.pending if p.choices)
                          if result.pending else
                          "the repairer finds nothing readable in these bytes")
        return out
    if not result.changed:
        out["why_not"] = "the repairer finds nothing to cure in the current bytes"
        out["document"] = result.document
        return out
    error = gate_error(result.document)
    if error:
        out["why_not"] = f"the repaired document does not read by the gate ({error})"
        return out
    out["available"] = True
    out["document"] = result.document
    if reference is not None:
        taken = sum(1 for a in result.actions if a.source == "reference")
        out["notes"].append(f"the last revision that reads was passed as the "
                            f"reference: {taken} piece(s) taken from it")
    return out


def by_replay(store: Any, ref: str, room_id: str, reference: Optional[Dict[str, Any]],
              salvage: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """The last revision that reads, with the operations logged after it."""
    from .oplog import journal_for
    if reference is None:
        return _method("replay", why_not=(
            "no earlier revision of this room reads (or this store keeps no "
            "history): there is nothing to replay the log onto"))
    journal = journal_for(store, room_id)
    if journal is None:
        return _method("replay", why_not="this room keeps no durable log of its "
                                         "operations (the store is in memory)")
    rows = journal.read_rows()
    entries = rows.get("rows") or []
    written = _parse_iso(reference.get("written_at"))
    if written is None:
        return _method("replay", why_not="the date of the last revision that reads "
                                         "is unknown: the log cannot be cut there")
    starts = [_parse_iso(r.get("at")) for r in entries if r.get("at")]
    starts = [s for s in starts if s is not None]
    if not entries or not starts:
        return _method("replay", why_not=(
            "the log of this room holds no operation: if anything changed after "
            f"revision {reference['revision']} it came by another path"),
            notes=["an empty log replays nothing"])
    if journal.unreadable:
        return _method("replay", why_not=f"the log has {journal.unreadable} line(s) "
                                         f"that do not read: a replay with holes "
                                         f"is not a replay")
    # the log must reach back to the revision: a pruned log has lost what came
    # between, and a partial replay is worse than none
    if min(starts) > written:
        return _method("replay", why_not=(
            f"the log only reaches back to {_iso(min(starts))}, after revision "
            f"{reference['revision']} was written ({reference['written_at']}): "
            f"what came between is not in it"))
    cut = written - timedelta(seconds=REPLAY_MARGIN_S)
    after = [r for r in entries
             if (_parse_iso(r.get("at")) or written) > cut]
    from . import ws as ws_module
    try:
        document, applied, refused, refusals = ws_module.replay_onto_scratch(
            room_id, reference["document"], [row["op"] for row in after])
    except Exception as exc:  # noqa: BLE001
        return _method("replay", why_not=(
            f"an operation of the log does not apply ({type(exc).__name__}: "
            f"{exc}): the log does not explain this room"))
    error = gate_error(document)
    if error:
        return _method("replay", why_not=f"the replayed document does not read "
                                         f"by the gate ({error})")
    notes = [f"revision {reference['revision']} with {len(after)} operation(s) of "
             f"the log after it: {applied} applied, {refused} refused by the "
             f"library as already superseded"]
    if refusals:
        notes.append("refused: " + "; ".join(refusals))
    notes.append("layout positions never travel in the log: those written after "
                 f"revision {reference['revision']} are not replayed")
    # the damaged file must not hold anything the replay lacks: what is not
    # explained by the log came by another path, and a replay would lose it
    if salvage is not None:
        missing: List[str] = []
        have = _ids(document)
        for gid, (nodes, edges) in _ids(salvage).items():
            mine = have.get(gid, (set(), set()))
            missing += [f"node {i} of {gid}" for i in sorted(nodes - mine[0])]
            missing += [f"edge {i} of {gid}" for i in sorted(edges - mine[1])]
        if missing:
            return _method("replay", why_not=(
                f"the damaged document still holds {len(missing)} record(s) the "
                f"log does not explain ({', '.join(missing[:5])}"
                f"{'…' if len(missing) > 5 else ''}): they came by another path "
                f"(a merge, an import, a write by hand), and a replay would lose "
                f"them"), notes=notes)
    return _method("replay", available=True, document=document, notes=notes,
                   replayed={"from_revision": reference["revision"],
                             "operations": len(after), "applied": applied,
                             "refused": refused})


# ══════════════════════════════════════════════════════════════════════════
# the embargo: what a repair that lost rights keeps closed
# ══════════════════════════════════════════════════════════════════════════

_DIGEST_RE = re.compile(r"(?:sha256:)?([0-9a-fA-F]{64})")


def _mentions_rights(text: str, edges: frozenset) -> bool:
    lowered = text.lower()
    return ("checksum" in lowered or any(e in lowered for e in edges)
            or any(f'"{t}"' in lowered or f"«{t}" in lowered for t in RIGHTS_NODE_TYPES))


def rights_touched(proposal: Dict[str, Any]) -> Tuple[bool, set]:
    """Whether what a repair lost carried rights, and which digests the
    remnants name. A loss the repairer cannot name record by record («whatever
    followed after the cut») is counted as touching rights: unknown is not
    harmless."""
    edges = _rights_edges()
    touched = False
    digests: set = set()
    for remnant in proposal.get("remnants") or []:
        value = remnant.get("value")
        text = remnant.get("text") or ""
        blob = text + " " + (json.dumps(value, ensure_ascii=False)
                             if value is not None else "")
        digests.update(m.lower() for m in _DIGEST_RE.findall(blob))
        if isinstance(value, dict):
            if (str(value.get("node_type") or "").lower() in RIGHTS_NODE_TYPES
                    or str(value.get("edge_type") or "") in edges
                    or (isinstance(value.get("data"), dict)
                        and value["data"].get("checksum"))):
                touched = True
        if blob.strip() and _mentions_rights(blob, edges):
            touched = True
    for loss in proposal.get("lost") or []:
        what = str(loss.get("what") or "")
        if what.startswith("whatever followed") or _mentions_rights(what, edges):
            touched = True
    return touched, digests


def _same_rights(a: Optional[Dict[str, Any]], b: Optional[Dict[str, Any]]) -> bool:
    if a is None or b is None:
        return a is b
    keep = lambda r: {k: v for k, v in r.items() if k != "embargo_active"}  # noqa: E731
    return keep(a) == keep(b)


def held_files(proposal: Dict[str, Any],
               before: List[Tuple[str, Dict[str, Dict[str, Any]]]]
               ) -> List[Dict[str, Any]]:
    """The files a repair keeps CLOSED until a person decides.

    Nothing when nothing was lost, or when what was lost carried no rights.
    Otherwise, compared with EVERY earlier state that reads (`before`: the
    damaged document when the gate reads it, the working copy, the last
    revision that reads — label and rights): every file whose rights after the
    repair are not what one of them said, and every file the remnants name that
    the result has lost. With no earlier state at all, every file the result
    names: a repair that cannot tell what it lost does not get to decide it was
    harmless."""
    if not proposal.get("available") or proposal.get("method") != "repair":
        return []
    if not proposal.get("lost"):
        return []
    touched, named = rights_touched(proposal)
    if not touched:
        return []
    document = proposal.get("document")
    after = rights_of(document) or {}
    held: Dict[str, str] = {}
    # 1 · rights records set aside, file by file where the record says which
    edges = _rights_edges()
    digest_at: Dict[str, Dict[str, str]] = {}
    for gid, section in _sections(document).items():
        for node in section.get("nodes") or []:
            if isinstance(node, dict) and isinstance(node.get("data"), dict):
                d = _norm(node["data"].get("checksum"))
                if d:
                    digest_at.setdefault(gid, {})[str(node.get("id"))] = d
    remnants = proposal.get("remnants") or []
    edge_ends = set()
    for remnant in remnants:
        value = remnant.get("value")
        gid = str((remnant.get("where") or {}).get("graph_id") or "")
        if isinstance(value, dict) and str(value.get("edge_type") or "") in edges:
            for end in (value.get("source"), value.get("target")):
                edge_ends.add(str(end))
                d = digest_at.get(gid, {}).get(str(end))
                if d:
                    held.setdefault(d, (
                        f"a record that carried its rights was set aside by the "
                        f"repair (edge {value.get('id')} {value.get('edge_type')})"))
    for remnant in remnants:
        value = remnant.get("value")
        gid = str((remnant.get("where") or {}).get("graph_id") or "")
        if (isinstance(value, dict)
                and str(value.get("node_type") or "").lower() in RIGHTS_NODE_TYPES
                and str(value.get("id")) not in edge_ends):
            for d in sorted(set(digest_at.get(gid, {}).values())):
                held.setdefault(d, (
                    f"a {value.get('node_type')} record of graph {gid} was set "
                    f"aside by the repair, and nothing says which file it spoke for"))
    if not before:
        for digest in sorted(set(after) | named):
            held.setdefault(digest, (
                "records that carried rights were lost, and no earlier state "
                "that reads says what this file's rights were"))
        return [{"digest": d, "why": w} for d, w in sorted(held.items())]
    for digest in sorted(set().union(*(set(r) for _, r in before)) | named):
        now = after.get(digest)
        for label, rights in before:
            if digest not in rights:
                continue
            was = rights[digest]
            if _same_rights(was, now) or digest in held:
                continue
            if now is None:
                held[digest] = f"the repair lost what the {label} said about this file"
            else:
                held[digest] = (f"its rights after the repair differ from what the "
                                f"{label} said (embargo {was.get('embargo')!r} → "
                                f"{now.get('embargo')!r}, licence "
                                f"{was.get('license')!r} → {now.get('license')!r})")
            break
        if digest not in held and digest in named and now is None:
            held[digest] = "the remnants name this file, and the repair lost it"
    return [{"digest": d, "why": w} for d, w in sorted(held.items())]


# ══════════════════════════════════════════════════════════════════════════
# the diagnosis, the preview
# ══════════════════════════════════════════════════════════════════════════

def basis_of(current_sha: str, current_revision: Optional[int], live: Any,
             at: str) -> Dict[str, Any]:
    return {"revision": current_revision, "sha256": current_sha,
            "live": (f"{live.instance}:{live.revision}"
                     if live is not None and live.retired is None else None),
            "at": at}


def same_basis(a: Dict[str, Any], b: Dict[str, Any]) -> bool:
    return all(a.get(k) == b.get(k) for k in ("revision", "sha256", "live"))


def examine(registry: Any, room_id: str, *, method: Optional[str] = None,
            choices: Optional[Dict[str, str]] = None,
            at: Optional[str] = None) -> Dict[str, Any]:
    """The diagnosis of a room and the proposal of a repair. WRITES NOTHING.

    Synchronous and heavy (it reads every earlier revision and may replay a
    log): the routes call it off the event loop."""
    module = repairer()
    if module is None:
        raise RuntimeError(unavailable_sentence())
    at = at or _now()
    descriptor = registry.descriptor(room_id)
    ref = descriptor.primary_ref
    store = registry.store
    live = registry.peek(room_id)

    blob, revision, digest = current_bytes(store, ref)
    findings = ([f.as_dict() for f in module.diagnose(blob, name=f"{ref}.em.json")]
                if blob is not None else [])
    current_doc: Any = None
    current_error: Optional[str] = None
    if blob is not None:
        try:
            current_doc = _loads(blob)
            current_error = gate_error(current_doc)
        except Exception as exc:  # noqa: BLE001
            from .room_faults import one_sentence
            current_error = one_sentence(exc)
            current_doc = None

    earlier = revisions_that_read(store, ref, revision)
    reference = None
    newest = next((r for r in earlier if r["reads"]), None)
    if newest is not None:
        found = store.raw_at(ref, newest["revision"])
        reference = {**newest, "bytes_": bytes(found[0]),
                     "document": _loads(bytes(found[0]))}

    name = f"{ref}.em.json"
    candidates = {
        "live": by_live(live, module),
        "repair": by_repair(blob, reference["bytes_"] if reference else None,
                            module, name=name, at=at, choices=choices),
    }
    salvage = candidates["repair"].get("document")
    if salvage is None and current_doc is not None and current_error is None:
        salvage = current_doc
    candidates["replay"] = by_replay(store, ref, room_id, reference, salvage)

    recommended = next((m for m in METHODS if candidates[m]["available"]), None)
    chosen = method or recommended
    if chosen is not None and chosen not in METHODS:
        raise ValueError(f"unknown method {chosen!r}: one of {', '.join(METHODS)}")

    # what the files' rights were BEFORE, for the embargo: every state that reads
    before: List[Tuple[str, Dict[str, Dict[str, Any]]]] = []
    if current_doc is not None and current_error is None:
        found_rights = rights_of(current_doc)
        if found_rights is not None:
            before.append(("damaged document", found_rights))
    if live is not None and live.retired is None and gate_error(live.document) is None:
        found_rights = rights_of(live.document)
        if found_rights is not None:
            before.append(("working copy in memory", found_rights))
    if reference is not None:
        found_rights = rights_of(reference["document"])
        if found_rights is not None:
            before.append((f"last revision that reads ({reference['revision']})",
                           found_rights))

    methods_out = []
    proposal = None
    for name_ in METHODS:
        cand = candidates[name_]
        held = held_files(cand, before)
        doc = cand.get("document")
        entry = {k: v for k, v in cand.items() if k != "document"}
        entry["held"] = held
        if doc is not None and cand["available"]:
            data = serialise(doc)
            entry["saved"] = inventory(doc)
            entry["sha256"] = sha256(data)
            entry["bytes"] = len(data)
        methods_out.append(entry)
        if name_ == chosen:
            proposal = {**entry, "_document": doc}

    needs_repair = bool(current_error) or any(
        f.get("severity") in ("does_not_open", "opens_with_losses") for f in findings)
    return {
        "room": room_id,
        "title": "" if descriptor.title == room_id else descriptor.title,
        "container": ref,
        "store": type(store).__name__,
        "current": {"revision": revision, "sha256": digest,
                    "bytes": len(blob) if blob is not None else None,
                    "reads": current_error is None and blob is not None,
                    "error": current_error},
        "findings": findings,
        "needs_repair": needs_repair,
        "fault": next((f for f in registry.faults.open_faults()
                       if f["room"] == room_id), None),
        "earlier_revisions": earlier,
        "reference_revision": reference["revision"] if reference else None,
        "live": ({"open": True, "members": len(live.members),
                  "unsaved": live.unsaved, "instance": live.instance,
                  "revision": live.revision}
                 if live is not None and live.retired is None else {"open": False}),
        "methods": methods_out,
        "recommended": recommended,
        "proposal": proposal,
        "basis": basis_of(digest, revision, live, at),
    }


def public(report: Dict[str, Any]) -> Dict[str, Any]:
    """The report as it goes out: without the document of the proposal."""
    out = dict(report)
    if out.get("proposal") is not None:
        out["proposal"] = {k: v for k, v in out["proposal"].items()
                           if k != "_document"}
    return out


# ══════════════════════════════════════════════════════════════════════════
# the book: every repair, and the files kept closed
# ══════════════════════════════════════════════════════════════════════════

class RepairBook:
    """The node's record of repairs and of the files they keep closed.

    One JSON file (`<dir>/repairs/book.json`) beside the rooms' register when the
    node has a directory for it (`EM_ROOM_DIR`, else `EM_SNAPSHOT_DIR`), memory
    otherwise — the same order and the same honesty as the rooms' register.
    Written whole, through a temporary file and a rename: a reader never sees
    half a book."""

    def __init__(self, path: Optional[os.PathLike] = None) -> None:
        self.path = pathlib.Path(path) if path is not None else None
        self._lock = threading.Lock()
        self._data: Dict[str, Any] = {"repairs": [], "held": {}}
        if self.path is not None and self.path.is_file():
            try:
                self._data = json.loads(self.path.read_text(encoding="utf-8"))
                self._data.setdefault("repairs", [])
                self._data.setdefault("held", {})
            except Exception:  # noqa: BLE001 — a book that does not read is said
                log.error("the repairs' book %s does not read: starting a new one "
                          "beside it", self.path)
                self.path = self.path.with_name(f"book.{_now().replace(':', '')}.json")

    @classmethod
    def from_env(cls, environ: Optional[Dict[str, str]] = None) -> "RepairBook":
        env = environ if environ is not None else os.environ
        directory = env.get("EM_ROOM_DIR") or env.get("EM_SNAPSHOT_DIR")
        if not directory:
            return cls(None)
        return cls(pathlib.Path(directory) / "repairs" / "book.json")

    def describe(self) -> str:
        return "memory (not durable)" if self.path is None else str(self.path)

    def _save(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._data, ensure_ascii=False, indent=1),
                       encoding="utf-8")
        tmp.replace(self.path)

    # ── repairs ──────────────────────────────────────────────────────────────

    def record(self, entry: Dict[str, Any], held: Iterable[Dict[str, Any]]) -> None:
        with self._lock:
            self._data["repairs"].append(entry)
            room = entry["room"]
            mine = self._data["held"].setdefault(room, {})
            for item in held:
                mine[_norm(item["digest"])] = {
                    "digest": _norm(item["digest"]), "why": item.get("why", ""),
                    "since": entry["at"], "repair": entry["id"]}
            if not mine:
                self._data["held"].pop(room, None)
            self._save()

    def repairs(self, room_id: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._lock:
            rows = [dict(r) for r in self._data["repairs"]
                    if room_id is None or r.get("room") == room_id]
        return list(reversed(rows))

    # ── the files kept closed ────────────────────────────────────────────────

    def is_held(self, digest: str) -> bool:
        key = _norm(digest)
        if not key or not self._data["held"]:
            return False
        with self._lock:
            return any(key in files for files in self._data["held"].values())

    def held(self, room_id: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._lock:
            out = []
            for room, files in sorted(self._data["held"].items()):
                if room_id is not None and room != room_id:
                    continue
                out += [{"room": room, **f} for f in files.values()]
        return out

    def release(self, room_id: str, digests: Optional[Iterable[str]], *,
                by: Optional[str], note: str = "") -> List[str]:
        """A person decides: these files open again (None = all of the room's).
        → the digests released. The decision stays in the book."""
        with self._lock:
            files = self._data["held"].get(room_id) or {}
            wanted = ({_norm(d) for d in digests} if digests is not None
                      else set(files))
            released = sorted(d for d in wanted if d in files)
            for d in released:
                files.pop(d, None)
            if not files:
                self._data["held"].pop(room_id, None)
            if released:
                self._data.setdefault("releases", []).append(
                    {"room": room_id, "digests": released, "by": by,
                     "at": _now(), "note": note})
                self._save()
        return released

    # ── the files a damaged embargo keeps closed (MICRO-DTC8, point 1) ─────

    def hold_damage(self, room_id: str, fingerprint: str, digests: Iterable[str], *,
                    why: str, at: Optional[str] = None,
                    findings: Optional[List[Dict[str, Any]]] = None) -> Optional[int]:
        """A read found pieces that carry rights and do not read: these files
        stay closed until a person decides. → how many were closed, or None
        when this damage (its `fingerprint`) was already met: what a person
        decided on it then (`release`) is not undone by the next read."""
        at = at or _now()
        with self._lock:
            seen = self._data.setdefault("damage", {}).setdefault(room_id, {})
            if fingerprint in seen:
                return None
            wanted = sorted({_norm(d) for d in digests if _norm(d)})
            seen[fingerprint] = {"at": at, "files": len(wanted), "why": why,
                                 "findings": list(findings or [])[:10]}
            mine = self._data["held"].setdefault(room_id, {})
            for digest in wanted:
                mine.setdefault(digest, {"digest": digest, "why": why, "since": at,
                                         "repair": None, "damage": fingerprint})
            if not mine:
                self._data["held"].pop(room_id, None)
            self._save()
        return len(wanted)

    # ── the files a restore keeps closed (MICRO-LF2, point 3) ─────────────

    def hold(self, room_id: str, items: Iterable[Dict[str, Any]], *,
             at: Optional[str] = None, source: Optional[Dict[str, Any]] = None
             ) -> List[str]:
        """These files stay closed until a person decides (`release`): a
        restore brought back a version that would have opened them, and the
        embargo that counts is today's. → the digests newly held."""
        at = at or _now()
        done: List[str] = []
        with self._lock:
            mine = self._data["held"].setdefault(room_id, {})
            for item in items:
                digest = _norm(item.get("digest"))
                if not digest or digest in mine:
                    continue
                mine[digest] = {"digest": digest, "why": item.get("why", ""),
                                "since": at, "repair": None,
                                **({"restore": dict(source)} if source else {})}
                done.append(digest)
            if not mine:
                self._data["held"].pop(room_id, None)
            if done:
                self._save()
        return done

    def damages(self, room_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """Every damage met, newest first: room, fingerprint, when, how many files."""
        with self._lock:
            rows = [{"room": room, "fingerprint": fp, **entry}
                    for room, entries in (self._data.get("damage") or {}).items()
                    if room_id is None or room == room_id
                    for fp, entry in entries.items()]
        return sorted(rows, key=lambda r: r.get("at") or "", reverse=True)

    def releases(self, room_id: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._lock:
            rows = [dict(r) for r in self._data.get("releases") or []
                    if room_id is None or r.get("room") == room_id]
        return list(reversed(rows))


def keep_damaged(store: Any, ref: str, blob: Optional[bytes], at: str) -> Optional[str]:
    """For a store WITHOUT history (a directory): the damaged bytes are copied
    aside before the repair writes over the file — «the damaged one stays where
    it is». `<root>/damaged/<ref>.<instant>.em.json.damaged`, a name the store's
    own listing (`*.em.json`) never picks up. → the path, or None (a store with
    history keeps its revisions by itself; memory has no bytes to keep)."""
    if blob is None or callable(getattr(store, "revisions", None)):
        return None
    root = getattr(store, "root", None)
    if root is None:
        return None
    safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in ref)
    stamp = at.replace(":", "").replace("-", "")
    target = pathlib.Path(root) / "damaged" / f"{safe}.{stamp}.em.json.damaged"
    target.parent.mkdir(parents=True, exist_ok=True)
    n = 1
    while target.exists():
        n += 1
        target = target.with_name(f"{safe}.{stamp}-{n}.em.json.damaged")
    target.write_bytes(blob)
    return str(target)
