"""AN EMBARGO THAT DOES NOT READ DOES NOT VANISH IN SILENCE (MICRO-DTC8, point 1;
E.D. 26 Dec 2026, «ok alle 5 domande», the fifth question of RIP2).

The gate is tolerant by design: it reads what it can and passes over what it
cannot. For most of a document that is a virtue. For the pieces that say WHO MAY
READ A FILE it is a hole: an `EmbargoNode` without an `id` cannot be reached by
its `has_embargo` edge, and the embargo is simply not there any more; a resource
whose `data` is a string has no `checksum`, and the file drops out of the rights
index; a `has_embargo` edge whose far end is missing says nothing. Each of these
reads «without errors» — and each publishes a file somebody had closed.

This module finds them. It reads a document the way s3Dgraphy's rights walk
does (`s3dgraphy.rights`: the same sections, the same field names, the same
edge kinds) and reports every piece that CARRIES OR COULD CARRY RIGHTS and that
the walk would pass over:

* the container: `graphs` (or `graph`) that is not an object, a graph that is
  not an object, `nodes`/`edges` that are not lists — whatever was there is
  unknown (→ the whole room);
* the study's own closure: a `header` that is not an object, or a study whose
  graph-scope embargo cannot be read (`study_metadata` raises while the header
  declares none) — `Room.embargo` reads such a study as «no embargo» (→ the
  whole room);
* a node that is not an object (→ the whole room: it could have been anything);
* a node with a `checksum` but no `id` (→ that file: its rights cannot reach it);
* a rights node (licence, embargo, author) without an `id` (→ the files its
  edges would have reached; none known → the whole room);
* a node whose `data` is not an object: its checksum, its embargo date, its
  licence are gone (→ the files whose digest the text still shows, or the files
  its edges reach; none → the whole room);
* a `checksum` that is not text (→ the whole room: which file it named is lost);
* a rights or chain edge (`has_license`, `has_embargo`, `has_author`,
  `has_linked_resource`, `dtc_had_output`, `dtc_had_input`) that is not an
  object, lacks an end, or whose end names no node of its graph (→ the files of
  the end that is there; none → the whole room);
* an edge that is not an object, or whose kind cannot be read (→ the whole room:
  it may have been a rights edge).

**What it does not flag, on purpose.** An embargo date nobody can parse: that is
s3Dgraphy's own decision («an embargo nobody can read is not a gate anybody
could lift», `study.embargo_active`), written and tested there, and a node is
not the place to overrule it. Duplicate ids, tombstones, stratigraphic nodes
without an id: the rights walk is not affected by them.

The answer is a `Damage`: the findings (code, where, a sentence), the digests
of the files involved, `whole_room` when they cannot be known, and a
`fingerprint` — the same damage gives the same fingerprint, so a decision a
person took on it (`release`) is not undone by the next read.

**The reporter.** `observed(room_id, document)` runs the finder and hands the
result to whoever `set_reporter` installed (`main`: it opens or closes the
fault of DTC6 with origin `rights` and keeps the files closed). It is called
where the gate reads a room (`digest_index`, at every rebuild) and by the
start-up round (`room_sweep`). It never raises: it is an echo of the read, not
a condition of the answer.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Optional, Set

log = logging.getLogger("stratigraph.rooms")

#: the edges the rights walk follows (s3dgraphy.rights `_RIGHTS_EDGES` and
#: `_CHAIN_EDGES`), read from the library when it says them
try:  # pragma: no cover — the library is a hard dependency
    from s3dgraphy import rights as _r
    RIGHTS_EDGES = frozenset(_r._RIGHTS_EDGES)
    CHAIN_EDGES = frozenset(_r._CHAIN_EDGES)
except Exception:  # noqa: BLE001
    RIGHTS_EDGES = frozenset({"has_license", "has_embargo", "has_author"})
    CHAIN_EDGES = frozenset({"has_linked_resource", "dtc_had_output", "dtc_had_input"})

WALKED_EDGES = RIGHTS_EDGES | CHAIN_EDGES

#: node types that ARE a rights statement (their own words: the class names of
#: s3Dgraphy and the lower-case spellings the importers write)
_RIGHTS_TYPE = re.compile(r"licen[cs]e|embargo|author", re.IGNORECASE)

_HEX64 = re.compile(r"(?<![0-9a-fA-F])[0-9a-fA-F]{64}(?![0-9a-fA-F])")

#: how many findings a Damage keeps by name (the count is always whole)
KEPT = 50


def _field(item: Any, *names: str) -> Any:
    if isinstance(item, dict):
        for name in names:
            if name in item:
                return item[name]
    return None


def _text(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, dict):
        picked = value.get("default") or next(iter(value.values()), None)
        return str(picked) if picked not in (None, "") else None
    text = str(value).strip()
    return text or None


def _norm(value: Any) -> str:
    if value in (None, "") or not isinstance(value, str):
        return ""
    text = value.strip()
    return (text.rsplit(":", 1)[-1] if ":" in text else text).lower()


def _alive(item: Any) -> bool:
    try:
        from s3dgraphy.crdt import is_removed
        return not is_removed(item)
    except Exception:  # noqa: BLE001 — a shape crdt cannot read is alive
        return True


@dataclass
class Damage:
    findings: List[Dict[str, Any]] = field(default_factory=list)
    digests: Set[str] = field(default_factory=set)
    whole_room: bool = False
    total: int = 0

    def add(self, code: str, where: str, sentence: str, *,
            digests: Iterable[str] = (), whole: bool = False) -> None:
        self.total += 1
        if len(self.findings) < KEPT:
            self.findings.append({"code": code, "where": where, "sentence": sentence,
                                  "whole_room": bool(whole)})
        self.digests.update(d for d in digests if d)
        self.whole_room = self.whole_room or whole
        self._keys.append(f"{code}@{where}")

    def __post_init__(self) -> None:
        self._keys: List[str] = []

    def __bool__(self) -> bool:
        return self.total > 0

    @property
    def fingerprint(self) -> str:
        return hashlib.sha256("\n".join(sorted(self._keys)).encode()).hexdigest()[:16]

    def summary(self) -> str:
        first = self.findings[0]["sentence"] if self.findings else ""
        more = f" (and {self.total - 1} more)" if self.total > 1 else ""
        return f"{self.total} piece(s) that carry rights do not read: {first}{more}"

    def as_dict(self) -> Dict[str, Any]:
        return {"total": self.total, "findings": list(self.findings),
                "digests": sorted(self.digests), "whole_room": self.whole_room,
                "fingerprint": self.fingerprint}


class RightsUnreadable(Exception):
    """What a fault of origin `rights` carries as its error."""

    def __init__(self, damage: Damage) -> None:
        self.damage = damage
        super().__init__(damage.summary())


def _sections(document: Any, damage: Damage) -> List[tuple]:
    """(key, graph) for every graph — and the container's own faults said."""
    if not isinstance(document, dict):
        damage.add("container_not_object", "document",
                   "the document is not an object: nothing in it can be read",
                   whole=True)
        return []
    out: List[tuple] = []
    if "graphs" in document:
        graphs = document["graphs"]
        if not isinstance(graphs, dict):
            damage.add("graphs_not_object", "graphs",
                       "`graphs` is not an object: none of its graphs is read",
                       whole=True)
        else:
            for key, graph in graphs.items():
                if isinstance(graph, dict):
                    out.append((str(key), graph))
                else:
                    damage.add("graph_not_object", f"graphs.{key}",
                               f"the graph {key!r} is not an object: it is not read",
                               whole=True)
    elif "nodes" in document:
        out.append(("", document))
    elif "graph" in document:
        graph = document["graph"]
        if isinstance(graph, dict):
            out.append(("graph", graph))
        elif graph is not None:
            damage.add("graph_not_object", "graph",
                       "`graph` is not an object: it is not read", whole=True)
    return out


def _closure(document: Dict[str, Any], damage: Damage, *,
             ask_library: bool = True) -> None:
    """The study's own closure: its header, its graph-scope embargo."""
    if "header" not in document:
        return
    header = document["header"]
    if header is not None and not isinstance(header, dict):
        damage.add("header_not_object", "header",
                   "the header is not an object: the study's visibility and "
                   "embargo cannot be read", whole=True)
        return
    header = header or {}
    if header.get("embargo") or header.get("embargo_until"):
        return                     # the header says it: the library is not asked
    if not ask_library:
        return
    try:
        from s3dgraphy.study import study_metadata
        study_metadata(document)
    except Exception as exc:  # noqa: BLE001 — exactly what `Room.embargo` swallows
        damage.add("study_embargo_unreadable", "header",
                   f"the study's own embargo cannot be read "
                   f"({type(exc).__name__}): the room would read as not embargoed",
                   whole=True)


def find(document: Any, *, closure: bool = True) -> Damage:
    """Every piece of this document that carries or could carry rights and that
    the rights walk would pass over. Never raises (a shape it cannot read is
    itself a finding).

    `closure=False` leaves out the study's graph-scope embargo: asking the
    library for it (`study_metadata`) costs ~0.57 s on a 4 MB document —
    measured on 26 Dec 2026, it is 99 % of this function — and the gate runs
    this at every revision of a live room. The gate passes instead what the
    room itself found when it read its embargo (`Room.embargo_error`); the
    start-up round asks the library."""
    damage = Damage()
    try:
        _find(document, damage, closure=closure)
    except Exception as exc:  # noqa: BLE001 — the finder itself gave up: say it
        damage.add("not_examined", "document",
                   f"the document could not be examined ({type(exc).__name__})",
                   whole=True)
    return damage


def _find(document: Any, damage: Damage, *, closure: bool = True) -> None:
    sections = _sections(document, damage)
    if isinstance(document, dict):
        _closure(document, damage, ask_library=closure)
    for key, graph in sections:
        at = f"graphs.{key}" if key and key != "graph" else (key or "graph")
        nodes = graph.get("nodes")
        edges = graph.get("edges")
        if nodes is not None and not isinstance(nodes, list):
            damage.add("nodes_not_list", f"{at}.nodes",
                       f"the nodes of {at} are not a list: none is read", whole=True)
            nodes = []
        if edges is not None and not isinstance(edges, list):
            damage.add("edges_not_list", f"{at}.edges",
                       f"the edges of {at} are not a list: none is read", whole=True)
            edges = []
        nodes = nodes or []
        edges = edges or []

        by_id: Dict[str, Dict[str, Any]] = {}
        for node in nodes:
            if isinstance(node, dict):
                nid = _field(node, "id", "node_id")
                if nid not in (None, ""):
                    by_id[str(nid)] = node

        # which edges touch which id (the walked kinds only)
        touching: Dict[str, List[Dict[str, Any]]] = {}
        for edge in edges:
            if not isinstance(edge, dict):
                continue
            kind = _text(_field(edge, "edge_type", "type"))
            if kind not in WALKED_EDGES:
                continue
            for end in (_field(edge, "source", "edge_source"),
                        _field(edge, "target", "edge_target")):
                if end not in (None, ""):
                    touching.setdefault(str(end), []).append(edge)

        def digest_of(node: Any) -> str:
            data = _field(node, "data")
            return _norm(data.get("checksum")) if isinstance(data, dict) else ""

        def files_of(node_id: str, depth: int = 2) -> Set[str]:
            """The files a node speaks for: its own, and those its walked
            edges reach within two steps (a statement → a resource, or a
            statement → a DTC step → its resources)."""
            seen = {node_id}
            frontier = [node_id]
            found: Set[str] = set()
            for _ in range(depth + 1):
                nxt = []
                for nid in frontier:
                    node = by_id.get(nid)
                    if node is not None:
                        d = digest_of(node)
                        if d:
                            found.add(d)
                    for edge in touching.get(nid, ()):
                        for end in (_field(edge, "source", "edge_source"),
                                    _field(edge, "target", "edge_target")):
                            end = str(end) if end not in (None, "") else ""
                            if end and end not in seen:
                                seen.add(end)
                                nxt.append(end)
                frontier = nxt
            return found

        for i, node in enumerate(nodes):
            where = f"{at}.nodes[{i}]"
            if not isinstance(node, dict):
                damage.add("node_not_object", where,
                           f"a node of {at} is not an object: what it said is unknown",
                           whole=True)
                continue
            if not _alive(node):
                continue
            nid = _field(node, "id", "node_id")
            kind = _text(_field(node, "type", "node_type")) or ""
            data = _field(node, "data")
            is_rights = bool(_RIGHTS_TYPE.search(kind))
            if data is not None and not isinstance(data, dict):
                text = data if isinstance(data, str) else json.dumps(data, default=str)
                found = {m.lower() for m in _HEX64.findall(text)}
                if not found and nid not in (None, ""):
                    found = files_of(str(nid))
                damage.add("data_not_object", where,
                           f"the data of the node {nid or '(no id)'!s} in {at} is "
                           f"not an object: its checksum, licence or embargo "
                           f"cannot be read", digests=found, whole=not found)
                continue
            checksum = data.get("checksum") if isinstance(data, dict) else None
            if checksum not in (None, "") and not isinstance(checksum, str):
                damage.add("checksum_not_text", where,
                           f"the checksum of the node {nid or '(no id)'!s} in {at} "
                           f"is not text: which file it names is lost", whole=True)
                continue
            if nid in (None, ""):
                if checksum:
                    damage.add("resource_without_id", where,
                               f"a node of {at} names a file but has no id: no "
                               f"licence or embargo can reach it",
                               digests=[_norm(checksum)])
                elif is_rights:
                    damage.add("statement_without_id", where,
                               f"a {kind} of {at} has no id: no edge reaches it, "
                               f"and what it states is lost", whole=True)

        for j, edge in enumerate(edges):
            where = f"{at}.edges[{j}]"
            if not isinstance(edge, dict):
                damage.add("edge_not_object", where,
                           f"an edge of {at} is not an object: it may have been a "
                           f"licence or an embargo", whole=True)
                continue
            if not _alive(edge):
                continue
            raw_kind = _field(edge, "edge_type", "type")
            if raw_kind is not None and not isinstance(raw_kind, (str, dict)):
                damage.add("edge_kind_unreadable", where,
                           f"the kind of an edge of {at} cannot be read: it may "
                           f"have been a licence or an embargo", whole=True)
                continue
            kind = _text(raw_kind)
            if kind not in WALKED_EDGES:
                continue
            ends = []
            for end in (_field(edge, "source", "edge_source"),
                        _field(edge, "target", "edge_target")):
                ends.append(str(end) if end not in (None, "") else "")
            missing = [e for e in ends if not e or e not in by_id]
            if not missing:
                continue
            label = edge.get("id") or f"#{j}"
            what = ("has no end" if any(not e for e in ends)
                    else f"names {', '.join(repr(e) for e in missing if e)}, "
                         f"which is not a node of {at}")
            if kind in RIGHTS_EDGES:
                # a statement that reaches nobody, or a resource/step whose
                # statement is gone: the files of every end still named —
                # the missing one included, through its other edges
                files: Set[str] = set()
                for e in ends:
                    if e:
                        files |= files_of(e)
                damage.add("rights_edge_dangling", where,
                           f"the {kind} edge {label} {what}: what it states is lost",
                           digests=files, whole=not files)
                continue
            # a CHAIN edge (step → resource). Its missing SOURCE loses nothing
            # the walk could see: had the step carried rights, its rights
            # edges would name it and be found above. Its missing TARGET is a
            # file the step's rights no longer reach — when the step HAS
            # rights; which file it was is not known any more.
            source, target = ends
            if target and target in by_id:
                continue
            if not source or source not in by_id:
                continue
            speaks = any(_text(_field(e, "edge_type", "type")) in RIGHTS_EDGES
                         for e in touching.get(source, ()))
            if not speaks:
                continue
            damage.add("chain_edge_dangling", where,
                       f"the {kind} edge {label} {what}: a file no longer "
                       f"receives the rights of the step that made it",
                       whole=True)


# ── the reporter ─────────────────────────────────────────────────────────────

_REPORTER: Optional[Callable[..., None]] = None


def set_reporter(reporter: Optional[Callable[..., None]]) -> None:
    """`reporter(room_id, damage_or_None, document=…, faults=…)` — installed by
    `main`. None switches the echo off."""
    global _REPORTER
    _REPORTER = reporter


def study_embargo_failed(damage: Damage, exc: BaseException) -> None:
    """The room itself could not read its study's embargo (`Room.embargo`)."""
    damage.add("study_embargo_unreadable", "header",
               f"the study's own embargo cannot be read ({type(exc).__name__}): "
               f"the room would read as not embargoed", whole=True)


def observed(room_id: str, document: Any, *, faults: Any = None,
             closure: bool = True, room: Any = None) -> Optional[Damage]:
    """The gate (or the round) has just read this room's document: look for the
    rights it passed over, and report. Never raises."""
    try:
        damage = find(document, closure=closure)
        error = None
        if room is not None and not closure:
            getattr(room, "embargo", None)   # read once per working copy, kept
            error = getattr(room, "embargo_error", None)
        if not closure and error is not None:
            study_embargo_failed(damage, error)
    except Exception:  # noqa: BLE001
        return None
    reporter = _REPORTER
    if reporter is not None:
        try:
            reporter(room_id, damage if damage else None, document=document,
                     faults=faults)
        except Exception:  # noqa: BLE001 — an echo, never a condition
            log.exception("room %r: the damaged rights could not be reported", room_id)
    return damage if damage else None


def room_digests(document: Any) -> Set[str]:
    """Every file this document names by a readable checksum."""
    out: Set[str] = set()
    sections = _sections(document, Damage())
    for _key, graph in sections:
        nodes = graph.get("nodes")
        for node in nodes if isinstance(nodes, list) else []:
            data = _field(node, "data")
            if isinstance(data, dict):
                d = _norm(data.get("checksum"))
                if d:
                    out.add(d)
    return out
