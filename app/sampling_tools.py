"""Finds and samples: the library writes them, this module reads the difference.

Decided by E.D. on 15 December 2026 (NIGHT MCP4), on the five-decision rationale
of that morning: a **sample** is a `SampleNode` (crmsci:S13) tied by
`sampled_from` to a unit, a cut or a find, never to a virtual one; a **single
find** is an SF (or RSF) of its unit. The **bag** was first counts on the
unit; since 23 December 2026 (s3Dgraphy, «il sacchetto diventa un nodo») it is
a `FindsBagNode` `collected_from` its unit, holding its counts by class and
part, and a piece taken out of it is `taken_out_of` the bag.

**The shape of what gets written is s3Dgraphy's, not this server's.**
`s3dgraphy.sampling` already renders A31–A42 as operations on a graph:
`add_sample`, `add_count`, `find_out_of_bag`, `set_recovery_state`. Writing
those same nodes and edges by hand here would be a second opinion about a thing
that already has one, and the two would drift the first time the datamodel
moved. So a tool does this instead:

1. it builds a **working copy** — a graph holding only the nodes the operation
   touches and their properties, nothing else;
2. it lets the library write into that copy;
3. it reads the **difference** and hands it back as the node's own generic
   operations (`add_node`, `add_edge`, `update_field`).

Nothing of the working copy reaches the room: a tool proposes, a person
confirms, and the operations then go the one way every write goes. The refusals
come free with it — a sample taken from a virtual unit is refused by the
library, in the library's own words, because that rule lives where the
datamodel lives.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional, Set, Tuple

#: the quantities a sample can carry, and the units each one admits; read from
#: the library so a unit added there needs no line here
try:                                             # pragma: no cover — s3dgraphy is a hard dependency
    from s3dgraphy.sampling import QUANTITIES, RECOVERY_STATES, SAMPLE_SOURCES
except Exception:                                # pragma: no cover
    QUANTITIES = {"weight": ("kg", "g", "lb"), "volume": ("m3", "cm3", "l", "ml")}
    RECOVERY_STATES = ("in_situ", "lifted")
    SAMPLE_SOURCES = ()


class SamplingRefused(Exception):
    """What the library said no to, in its own words."""


def _is_property_edge(edge: Dict[str, Any]) -> bool:
    return str(edge.get("edge_type") or edge.get("type") or "") == "has_property"


def _section_of(graph: Any) -> Dict[str, Any]:
    from s3dgraphy import api as em

    return em.graph_to_emjson(graph)["graph"]


def working_copy(nodes: Dict[str, Dict[str, Any]], edges: List[Dict[str, Any]],
                 wanted: Set[str]) -> Tuple[Any, Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]]]:
    """A graph with the named nodes, their properties, and nothing else.

    Small on purpose: a room's section can hold tens of thousands of nodes, and
    a tool that loaded all of them to write one find would make the phone wait
    for the whole excavation. What the library needs to decide is the TYPE of
    what is named (is this a unit, a cut, a find?) and what is already written
    on it (a count of that bag, in that class) — that is these nodes and their
    properties.
    """
    from s3dgraphy import api as em

    keep: Set[str] = set(wanted)
    # THE BAGS OF A NAMED UNIT COME WITH IT. Since the bag became a node
    # (s3Dgraphy, E.D. 23 Dec 2026) its counts live on the bag, not on the
    # unit: a copy without the bags would let the library make again a bag
    # that is already written — an `add_node` of a node the room has — and a
    # count that changes would not read as a change (a proposal that should be
    # delicate would pass as normal).
    for edge in edges:
        if (str(edge.get("edge_type") or edge.get("type") or "") == "collected_from"
                and str(edge.get("target") or "") in wanted):
            keep.add(str(edge.get("source") or ""))
    owners = set(keep)
    for edge in edges:
        if _is_property_edge(edge) and str(edge.get("source") or "") in owners:
            keep.add(str(edge.get("target") or ""))
    taken = [dict(nodes[nid]) for nid in keep if nid in nodes]
    inside = {str(n.get("id")) for n in taken}
    took_edges = [dict(e) for e in edges
                  if str(e.get("source") or "") in inside
                  and str(e.get("target") or "") in inside]
    doc = {"header": {"format": "em.json", "version": "1.0"},
           "graphs": {"w": {"graph_id": "w", "name": "w",
                            "nodes": taken, "edges": took_edges}},
           "active_graph_id": "w"}
    graph, _warnings = em.load_emjson(doc)
    # THE BEFORE IMAGE IS TAKEN FROM THE GRAPH, not from the dicts that went in:
    # loading normalises (a graph gives itself the nodes it needs to hold a
    # position, for one), and a difference measured against the input would
    # report those as things the tool proposes to write. Measured against the
    # loaded graph, only what the library writes shows up.
    was = _section_of(graph)
    before_nodes = {str(n.get("id")): dict(n) for n in was.get("nodes") or []}
    before_edges = {str(e.get("id") or ""): dict(e) for e in was.get("edges") or []}
    return graph, before_nodes, before_edges


def difference(graph: Any, before_nodes: Dict[str, Dict[str, Any]],
               before_edges: Dict[str, Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[str]]:
    """The operations that turn the room into what the library just wrote.

    Returns `(ops, replaced)`: `replaced` names the values that were already
    written and now say something else — what makes a proposal delicate.
    """
    after = _section_of(graph)
    ops: List[Dict[str, Any]] = []
    replaced: List[str] = []
    for node in after.get("nodes") or []:
        nid = str(node.get("id") or "")
        was = before_nodes.get(nid)
        if was is None:
            ops.append({"op": "add_node", "id": nid, "node": dict(node)})
            continue
        if str(node.get("description") or "") != str(was.get("description") or ""):
            replaced.append(str(node.get("name") or nid))
            ops.append({"op": "update_field", "node_id": nid, "field": "description",
                        "value": node.get("description")})
        if (node.get("data") or {}) != (was.get("data") or {}):
            ops.append({"op": "update_field", "node_id": nid, "field": "data",
                        "value": node.get("data") or {}})
    for edge in after.get("edges") or []:
        eid = str(edge.get("id") or "")
        if eid not in before_edges:
            ops.append({"op": "add_edge", "id": eid,
                        "edge_type": str(edge.get("edge_type") or ""),
                        "source": str(edge.get("source") or ""),
                        "target": str(edge.get("target") or "")})
    return ops, replaced


def write_with(library_call: Callable[[Any], Any], nodes: Dict[str, Dict[str, Any]],
               edges: List[Dict[str, Any]], wanted: Set[str]
               ) -> Tuple[List[Dict[str, Any]], List[str], Any]:
    """Run one library call on a working copy; give back its operations.

    Whatever the library refuses — a source that cannot be sampled, a unit of
    measure it does not admit, a number already taken — comes back as
    :class:`SamplingRefused` carrying its sentence, which the tool reads back to
    the person instead of a stack trace.
    """
    graph, before_nodes, before_edges = working_copy(nodes, edges, wanted)
    try:
        answer = library_call(graph)
    except (KeyError, ValueError) as exc:
        raise SamplingRefused(str(exc).strip("'\"")) from None
    ops, replaced = difference(graph, before_nodes, before_edges)
    return ops, replaced, answer


# ── the four gestures of the field, each one a call on the working copy ─────
#
# They read as the phrasebook says them (A31–A42), and each one is a thin wrap
# around the library function that already knows the shape. The only one with
# code of its own is the find that was never in a bag: the library's
# `find_out_of_bag` ties the find to a bag by definition, and a find nobody
# took out of a bag has no bag to declare — so that case builds the node from
# the library's OWN classes instead, and the edge with the id convention the
# whole ecosystem uses (`source__type__target`).

def make_find(graph: Any, *, unit_id: str, find_id: str, name: str,
              description: str, node_type: str = "SF",
              container: str = "") -> Any:
    from s3dgraphy import sampling as lib

    if container:
        return lib.find_out_of_bag(graph, unit_id, container, find_id,
                                   name=name, description=description,
                                   node_type=node_type)
    from s3dgraphy.nodes.stratigraphic_node import (ReusedSpecialFind,
                                                    SpecialFindUnit)
    if graph.find_node_by_id(unit_id) is None:
        raise KeyError(unit_id)
    cls = {"SF": SpecialFindUnit, "RSF": ReusedSpecialFind}.get(node_type)
    if cls is None:
        raise ValueError("a find is an SF or an RSF")
    find = cls(node_id=find_id, name=name or find_id, description=description)
    graph.add_node(find)
    graph.add_edge(f"{find_id}__is_part_of__{unit_id}", find_id, unit_id, "is_part_of")
    return find


def set_property(graph: Any, node_id: str, name: str, value: Any,
                 data: Optional[Dict[str, Any]] = None) -> Any:
    """One more thing said about a find — its material, its measurements —
    written the way the library writes a property of a sample."""
    from s3dgraphy import sampling as lib

    return lib._property(graph, node_id, name, value, data=data or {})
