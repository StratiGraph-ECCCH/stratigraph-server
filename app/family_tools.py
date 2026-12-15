"""THE FAMILY TOOLS: the verbs of the field, typed, each one a proposal.

Decided by E.D. on 13 December 2026 (NIGHT MCP2). Two planes. The MECHANISM of
the MCP surface — who comes in, proposal → preview → confirmation, the author is
whoever confirms, provenance, risk — is one, and lives in `app/mcp.py` and
`app/proposals.py`. The FAMILIES of commands (F01–F12) decide which typed tools
a client sees; the catalogue is written in stratigraph-templates
(`phrasebook/tools.yaml`) and read here through `app/phrasebook.py`.

**A tool proposes; it never writes.** What a tool returns is a *plan*: the
generic operations the proposal is made of, the risk class, and the sentence
that reads it back to the person. `app/mcp.py` turns the plan into a proposal
beside the room; a person confirms it, and only then does it go the way every
write goes (`ws.apply_from_connector`). `tests/test_write_paths.py` stays at two.

**The translation follows the reference sheet's recipe** (iccd-us-2021,
compiled in stratigraph-templates), box by box: the description is the unit's
own `description`; colour, consistency, interpretation, dating and the others
are property nodes hanging from the unit with `has_property`; a relation is an
edge with the id `source__type__target` (the convention EMStudio and
StratiField already use, so that the same relation said and drawn is ONE edge);
an attachment is a `document` node with `has_documentation`.

**The checks come before the proposal**: the unit exists in this room (and, when
two areas share a number, the area says which), the number is free
(`app/numbers.py`), the relation is not already there, the term is in its
vocabulary, the file is in this room's bucket. A proposal that cannot be
written is not made.

**The risk is in the tool.** `read` answers and proposes nothing; `normal` is a
proposal any gesture confirms; `delicate` — changing a written value, removing
a relation, deleting a unit — is a proposal whose confirmation declares an
explicit gesture, never the voice. A normal tool that would replace a value
already written becomes delicate for that proposal (`escalates: on_overwrite`).
"""

from __future__ import annotations

import re
import uuid
from typing import Any, Dict, Iterable, List, Optional, Tuple

from . import numbers as numbers_module
from . import phrasebook as phrasebook_module
from . import sampling_tools

#: what the readback is written in today; a client asks for one with `lang`
LANGUAGES = ("en", "it")

RISK_ORDER = {"read": 0, "normal": 1, "delicate": 2}

_SHA = re.compile(r"^(sha256:)?([0-9a-f]{64})$")
_UNIT_REF = re.compile(r"^\s*([A-Za-z]{1,8})?\s*[-\s]?\s*(\d{1,9})\s*$")


class ToolRefusal(Exception):
    """A tool that cannot make its proposal, with the sentence that says why
    and what to do instead. Answered as a tool result with `isError: true`, so
    a client — and the model behind it — reads it as an answer, not a crash."""

    def __init__(self, message: str, **details: Any) -> None:
        super().__init__(message)
        self.message = message
        self.details = details


# ── the catalogue ───────────────────────────────────────────────────────────

def catalogue() -> Dict[str, Any]:
    return phrasebook_module.catalogue()


def _by_id(items: Iterable[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    return {str(i.get("id")): i for i in items or []}


def _words(entry: Dict[str, Any], lang: str) -> str:
    return str(entry.get(lang) or entry.get("en") or entry.get("id") or "")


def tool_names() -> List[str]:
    try:
        return [t["name"] for t in catalogue().get("tools") or []]
    except phrasebook_module.PhrasebookMissing:
        return []


def _field_schema(field: Dict[str, Any], cat: Dict[str, Any]) -> Dict[str, Any]:
    kind = field.get("type")
    if kind in ("text", "longtext"):
        return {"type": "string"}
    if kind == "integer":
        return {"type": "integer", "minimum": 0}
    if kind == "number":
        return {"type": "number"}
    if kind == "unit_ref":
        return {"type": "string",
                "description": "a unit of this room: its number ('2041'), its "
                               "label and number ('US 2041') or its node id"}
    if kind == "object_ref":
        return {"type": "string",
                "description": "a file deposited in this room's bucket, named by "
                               "its digest: 'sha256:<64 hex>'"}
    if kind == "choice":
        source = field.get("from")
        if source == "unit_kinds":
            values = list((cat.get("unit_kinds") or {}).keys())
        elif source in ("relations", "quantities", "correctable"):
            values = [str(i["id"]) for i in cat.get(source) or []]
        else:
            values = [str(v) for v in field.get("values") or []]
        return {"type": "string", "enum": values}
    if kind == "term":
        block = (cat.get("vocabularies") or {}).get(field.get("scheme") or "") or {}
        labels = [str((t.get("labels") or {}).get("en") or t.get("concept"))
                  for t in block.get("terms") or []]
        return {"type": "string",
                "description": ("a term of the vocabulary " + str(field.get("scheme"))
                                + ": " + ", ".join(labels)
                                + " — or its label in another language, or the "
                                  "concept's IRI")}
    return {"type": "string"}


#: what every tool takes besides its own fields
_COMMON = {
    "room": {"type": "string", "description": "the room's id"},
    "lang": {"type": "string",
             "description": "the language of the readback (en, it) and of the "
                            "text written (a BCP 47 tag); default en"},
    "graph_id": {"type": "string",
                 "description": "the graph of the study; default the active one"},
}
_PROPOSING = {
    "model": {"type": "string",
              "description": "the model that interpreted what was said, if any"},
    "note": {"type": "string"},
    "source": {"type": "object",
               "description": "where this came from: object (the recording's "
                              "digest in the bucket), start and end (seconds), "
                              "transcript_version, engine (an id of the node's "
                              "list of models), path (rules | llm), phrase (an id "
                              "of the phrasebook)"},
}


def mcp_tools() -> List[Dict[str, Any]]:
    """The tools of the catalogue, as MCP declares tools. Unavailable ones are
    declared too, with the reason in their description: a client that knows a
    family exists and why it waits is better off than one that never heard."""
    try:
        cat = catalogue()
    except phrasebook_module.PhrasebookMissing:
        return []
    out: List[Dict[str, Any]] = []
    for tool in cat.get("tools") or []:
        risk = str(tool.get("risk") or "normal")
        summary = str((tool.get("summary") or {}).get("en") or "")
        if tool.get("status") != "available":
            reason = str((tool.get("reason") or {}).get("en") or "")
            out.append({"name": tool["name"],
                        "description": f"NOT AVAILABLE on this node ({tool['family']}): {reason}",
                        "inputSchema": {"type": "object",
                                        "properties": {"room": _COMMON["room"]}},
                        "annotations": {"title": summary, "readOnlyHint": True}})
            continue
        props: Dict[str, Any] = dict(_COMMON)
        if risk != "read":
            props.update(_PROPOSING)
        required = ["room"]
        for field in tool.get("fields") or []:
            props[field["name"]] = _field_schema(field, cat)
            if field.get("required"):
                required.append(field["name"])
        if risk == "read":
            tail = " Reads only: proposes nothing."
        elif risk == "delicate":
            tail = (" This does NOT change the study: it makes a DELICATE proposal, "
                    "confirmed only with an explicit gesture (touch, click, "
                    "keyboard), never by voice.")
        else:
            tail = (" This does NOT change the study: it makes a proposal that a "
                    "person in the room confirms.")
            if tool.get("escalates") == "on_overwrite":
                tail += " It becomes delicate if it would replace a value already written."
        out.append({"name": tool["name"],
                    "description": f"{summary}{tail} [{tool['family']}, risk {risk}]",
                    "inputSchema": {"type": "object", "properties": props,
                                    "required": required},
                    "annotations": {"title": summary,
                                    "readOnlyHint": risk == "read",
                                    "destructiveHint": risk == "delicate"}})
    return out


# ── reading a section ───────────────────────────────────────────────────────

def _live(section: Dict[str, Any]) -> Tuple[Dict[str, Dict[str, Any]], List[Dict[str, Any]]]:
    try:
        from s3dgraphy.crdt import live_edges, live_nodes
        nodes = live_nodes(section)
        edges = live_edges(section)
    except ImportError:                                     # pragma: no cover
        nodes = list(section.get("nodes") or [])
        edges = list(section.get("edges") or [])
    return ({str(n.get("id")): n for n in nodes if isinstance(n, dict)},
            [e for e in edges if isinstance(e, dict)])


def _edge_type(edge: Dict[str, Any]) -> str:
    return str(edge.get("edge_type") or edge.get("type") or "")


def _unit_types(cat: Dict[str, Any]) -> set:
    return set((cat.get("unit_kinds") or {}).values())


class Unit:
    """One unit as the tools speak of it: id, label, number, area, name."""

    def __init__(self, node: Dict[str, Any], nodes: Dict[str, Dict[str, Any]],
                 edges: List[Dict[str, Any]]) -> None:
        self.node = node
        self.id = str(node.get("id"))
        self.area = numbers_module.area_of_unit(node, nodes, edges) or ""
        code, number, _ = numbers_module.unit_key(node, self.area)
        self.kind = code or str(node.get("node_type") or "")
        self.number = number
        self.name = str(node.get("name") or self.id)

    def slots(self) -> Dict[str, str]:
        return {"kind": self.kind, "number": self.number or self.name,
                "area": self.area, "unit_name": self.name,
                "description": str(self.node.get("description") or "")}


def units(section: Dict[str, Any], cat: Dict[str, Any]) -> List[Unit]:
    nodes, edges = _live(section)
    wanted = _unit_types(cat)
    return [Unit(n, nodes, edges) for n in nodes.values()
            if str(n.get("node_type") or "") in wanted]


def resolve_unit(section: Dict[str, Any], cat: Dict[str, Any], ref: Any,
                 area: Any = "", *, what: str = "unit") -> Unit:
    text = str(ref or "").strip()
    if not text:
        raise ToolRefusal(f"say which {what}: its number, or its label and number")
    found = units(section, cat)
    for unit in found:
        if unit.id == text:
            return unit
    match = _UNIT_REF.match(text)
    if not match:
        named = [u for u in found if u.name.lower() == text.lower()]
        if len(named) == 1:
            return named[0]
        raise ToolRefusal(f"«{text}» does not name a unit: say its number "
                          f"('2041') or its label and number ('US 2041')")
    label, number = (match.group(1) or "").upper(), int(match.group(2))
    hits = [u for u in found if u.number and int(u.number) == number
            and (not label or u.kind.upper() == label)]
    wanted_area = str(area or "").strip()
    if wanted_area:
        hits = [u for u in hits if u.area == wanted_area]
    where = f" in area {wanted_area}" if wanted_area else ""
    if not hits:
        raise ToolRefusal(f"there is no unit {text}{where} in this room: create it "
                          f"first (create_unit), or check the number",
                          unit=text, area=wanted_area)
    if len(hits) > 1:
        names = ", ".join(f"{u.name}" + (f" (area {u.area})" if u.area else "")
                          for u in hits)
        raise ToolRefusal(f"{text} names more than one unit here — {names}: say "
                          f"the area", candidates=[u.id for u in hits])
    return hits[0]


def _properties_of(unit_id: str, nodes: Dict[str, Dict[str, Any]],
                   edges: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for e in edges:
        if _edge_type(e) == "has_property" and str(e.get("source")) == unit_id:
            node = nodes.get(str(e.get("target")))
            if node:
                out.append(node)
    return out


def _property_type(node: Dict[str, Any]) -> str:
    data = node.get("data") if isinstance(node.get("data"), dict) else {}
    return str(data.get("property_type") or node.get("name") or "")


# ── the readback ────────────────────────────────────────────────────────────

_SEGMENT = re.compile(r"\[([^\[\]]*)\]")
_SLOT = re.compile(r"\{(\w+)\}")


def fill(template: str, slots: Dict[str, Any]) -> str:
    """`{slot}` is a value; `[ … ]` is dropped when a slot inside is empty."""
    def keep(match: "re.Match[str]") -> str:
        inside = match.group(1)
        names = _SLOT.findall(inside)
        if any(str(slots.get(n) if slots.get(n) is not None else "").strip() == ""
               for n in names):
            return ""
        return inside
    text = _SEGMENT.sub(keep, template or "")
    return _SLOT.sub(lambda m: str(slots.get(m.group(1)) if slots.get(m.group(1))
                                   is not None else ""), text).strip()


def readbacks(tool: Dict[str, Any], slots_by_lang: Dict[str, Dict[str, Any]]) -> Dict[str, str]:
    return {lang: fill(str(text), slots_by_lang.get(lang) or slots_by_lang.get("en") or {})
            for lang, text in (tool.get("readback") or {}).items()}


# ── the closed values ───────────────────────────────────────────────────────

def match_term(cat: Dict[str, Any], scheme: str, value: Any) -> Dict[str, Any]:
    """`{concept, labels}` of the term `value` names — its IRI, or a label or a
    synonym in any language. Refused with the labels there are."""
    block = (cat.get("vocabularies") or {}).get(scheme) or {}
    terms = block.get("terms") or []
    said = str(value or "").strip()
    low = said.casefold()
    for term in terms:
        if said == term.get("concept"):
            return term
        if any(low == str(l).casefold() for l in (term.get("labels") or {}).values()):
            return term
        if any(low == str(a).casefold()
               for alts in (term.get("alt") or {}).values() for a in alts):
            return term
    labels = ", ".join(str((t.get("labels") or {}).get("en") or "") for t in terms)
    raise ToolRefusal(f"«{said}» is not a term of {scheme}: it takes {labels} "
                      f"(or the same in another language)", scheme=scheme)


def _choice(cat: Dict[str, Any], source: str, value: Any, what: str) -> Dict[str, Any]:
    items = _by_id(cat.get(source) or [])
    said = str(value or "").strip()
    if said in items:
        return items[said]
    for item in items.values():
        if said.casefold() in (str(item.get("en") or "").casefold(),
                               str(item.get("it") or "").casefold()):
            return item
    raise ToolRefusal(f"«{said}» is not a {what}: one of {', '.join(items)}")


def _kind(cat: Dict[str, Any], value: Any) -> Tuple[str, str]:
    kinds = cat.get("unit_kinds") or {}
    said = str(value or "").strip()
    for label, node_type in kinds.items():
        if said.casefold() == label.casefold():
            return label, node_type
    raise ToolRefusal(f"«{said}» is not a kind of unit here: one of {', '.join(kinds)}")


# ── the plans ───────────────────────────────────────────────────────────────

def _new_id() -> str:
    return uuid.uuid4().hex


def _edge_op(source: str, edge_type: str, target: str) -> Dict[str, Any]:
    return {"op": "add_edge", "id": f"{source}__{edge_type}__{target}",
            "edge_type": edge_type, "source": source, "target": target}


def _lang_tag(args: Dict[str, Any]) -> str:
    tag = str(args.get("lang") or "").strip()
    return tag or "und"


class Plan:
    """What a tool hands back: operations, risk, readback, answer."""

    def __init__(self, tool: Dict[str, Any]) -> None:
        self.tool = tool
        self.ops: List[Dict[str, Any]] = []
        self.risk = str(tool.get("risk") or "normal")
        self.readback: Dict[str, str] = {}
        self.answer: Dict[str, Any] = {}
        self.overwrites: List[str] = []

    def escalate(self, what: str) -> None:
        self.overwrites.append(what)
        if self.tool.get("escalates") == "on_overwrite" or self.risk == "delicate":
            self.risk = "delicate"


def _write_value(plan: Plan, cat: Dict[str, Any], unit: Unit, field_id: str,
                 value: Any, nodes: Dict[str, Dict[str, Any]],
                 edges: List[Dict[str, Any]], lang_tag: str,
                 *, must_exist: bool = False) -> Optional[Dict[str, str]]:
    """The ops for one correctable value, and `{en, it}` of what it says — or
    None when the value is already the one written (nothing to propose)."""
    entry = _by_id(cat.get("correctable") or []).get(field_id)
    if entry is None:
        raise ToolRefusal(f"{field_id} is not a value the field tools write")
    scheme = entry.get("scheme") or ""
    if scheme:
        term = match_term(cat, scheme, value)
        written = str(term["concept"])
        shown = {lang: str((term.get("labels") or {}).get(lang) or written)
                 for lang in LANGUAGES}
        concept = {"concept": written,
                   "label": str((term.get("labels") or {}).get("en") or "")}
    else:
        written = str(value if value is not None else "").strip()
        if not written:
            raise ToolRefusal(f"{field_id} needs a value")
        shown = {lang: written for lang in LANGUAGES}
        concept = None

    if entry.get("target") == "description":
        before = str(unit.node.get("description") or "")
        if must_exist and not before:
            raise ToolRefusal(f"{unit.name} has no {entry['en']} written yet: "
                              f"describe_unit writes it", before="")
        if before == written:
            return None
        if before:
            plan.escalate(field_id)
        plan.ops.append({"op": "update_field", "node_id": unit.id,
                         "field": "description", "value": written})
        plan.answer.setdefault("before", {})[field_id] = before
        return shown

    existing = [p for p in _properties_of(unit.id, nodes, edges)
                if _property_type(p) == field_id]
    if must_exist and not existing:
        raise ToolRefusal(f"{unit.name} has no {entry['en']} written yet: the tool "
                          f"that writes it is describe_unit, interpret_unit or "
                          f"date_unit")
    if existing:
        prop = existing[0]
        before = str(prop.get("description") or "")
        plan.answer.setdefault("before", {})[field_id] = before
        if before == written:
            return None
        plan.escalate(field_id)
        plan.ops.append({"op": "update_field", "node_id": str(prop.get("id")),
                         "field": "description", "value": written})
        if concept is not None:
            plan.ops.append({"op": "update_field", "node_id": str(prop.get("id")),
                             "field": "data.concept", "value": concept})
        return shown
    pid = _new_id()
    data: Dict[str, Any] = {"property_type": field_id, "lang": lang_tag}
    if concept is not None:
        data["concept"] = concept
    plan.ops.append({"op": "add_node", "id": pid,
                     "node": {"id": pid, "node_type": "property", "name": field_id,
                              "description": written, "data": data}})
    plan.ops.append(_edge_op(unit.id, "has_property", pid))
    return shown


def _values_sentence(cat: Dict[str, Any], said: List[Tuple[str, Dict[str, str]]],
                     lang: str) -> str:
    entries = _by_id(cat.get("correctable") or [])
    return "; ".join(f"{_words(entries[f], lang)} {shown.get(lang) or shown.get('en')}"
                     for f, shown in said)


# ── finds and samples (F05, F06) ────────────────────────────────────────────
#
# The shape of what gets written is s3Dgraphy's: `app/sampling_tools.py` runs
# the library on a working copy and reads the difference. What belongs HERE is
# what a tool of this node owes the person: the checks before the proposal (the
# unit is in this room, the number is free, a bag says its container), the
# sentence read back, and the risk — a count that was already written and now
# says something else is a delicate proposal, like any other overwrite.

def _named_node(nodes: Dict[str, Dict[str, Any]], text: str) -> Optional[Dict[str, Any]]:
    """A node of this room called exactly that — by id or by name."""
    wanted = str(text or "").strip()
    if not wanted:
        return None
    if wanted in nodes:
        return nodes[wanted]
    for node in nodes.values():
        if str(node.get("name") or "").strip().lower() == wanted.lower():
            return node
    return None


def _sampling_source(section: Dict[str, Any], cat: Dict[str, Any],
                     nodes: Dict[str, Dict[str, Any]], ref: Any, area: Any) -> Tuple[str, str]:
    """What a sample was taken from: a unit, a cut — or a find, by its number.

    `(id, name)`. A unit is resolved the way every tool resolves one; a find is
    not a unit and has no area, so it is looked up by its own number. What may
    be sampled AT ALL is the library's rule, not this one's: it refuses a
    virtual unit in its own words, and that refusal travels back whole.
    """
    found = _named_node(nodes, ref)
    if found is not None and str(found.get("node_type") or "") in ("SF", "RSF"):
        return str(found.get("id")), str(found.get("name") or found.get("id"))
    unit = resolve_unit(section, cat, ref, area)
    return unit.id, unit.name


#: I tipi di nodo che in EM sono un autore. **Nodi EM, non CIDOC generici**:
#: il grafo di lavoro porta le classi del linguaggio (`AuthorNode`,
#: `AuthorAINode`), e `E21 Person` è quello che la proiezione RDF ne fa — la
#: strategia «registro completo, nodi pochi» vale qui come altrove. Un E21
#: scritto nel grafo sarebbe un'ontologia di passaggio dentro i dati di lavoro.
AUTHOR_TYPES = ("author", "author_ai")


def _author_or_refuse(nodes: Dict[str, Dict[str, Any]], said: str) -> Dict[str, Any]:
    """Chi ha fatto il prelievo, fra gli autori di questa stanza.

    Si cerca per id, per nome e per ORCID, perché sul campo si dice il nome e
    nella scheda si scrive l'ORCID. **Quello che non si fa è lasciar cadere il
    nome in silenzio**: se chi ha prelevato il campione non è un autore che
    questa stanza conosce, lo strumento lo dice invece di scrivere un campione
    senza mano — un dato che sparisce fra una frase detta e una scheda scritta
    è peggio di un rifiuto, perché nessuno lo cerca.
    """
    wanted = said.strip()
    for node in nodes.values():
        if str(node.get("node_type") or "") not in AUTHOR_TYPES:
            continue
        data = node.get("data") if isinstance(node.get("data"), dict) else {}
        if wanted in (str(node.get("id")), str(node.get("name") or "").strip(),
                      str(data.get("orcid") or "").strip()):
            return node
        if str(node.get("name") or "").strip().lower() == wanted.lower():
            return node
    known = sorted(str(n.get("name") or n.get("id"))
                   for n in nodes.values()
                   if str(n.get("node_type") or "") in AUTHOR_TYPES)
    raise ToolRefusal(
        f"«{said}» non è un autore di questa stanza, e un campione senza la "
        f"mano che l'ha prelevato perde proprio quello che stavi dicendo: "
        f"nominalo col suo ORCID"
        + (f", o con uno di questi — {', '.join(known)}" if known else
           " (in questa stanza non ce n'è ancora nessuno)")
        + ". Oppure lascia la casella vuota.",
        authors=known)


def _quantity(args: Dict[str, Any], what: str) -> Optional[Tuple[float, str]]:
    value = args.get(what)
    if value in (None, ""):
        return None
    units = str(args.get(f"{what}_units") or "").strip()
    admitted = sampling_tools.QUANTITIES.get(what, ())
    if units not in admitted:
        raise ToolRefusal(f"say the unit of the {what}: {', '.join(admitted)}")
    try:
        return float(value), units
    except (TypeError, ValueError):
        raise ToolRefusal(f"the {what} is a number") from None


def _free_number(nodes: Dict[str, Dict[str, Any]], number: str, what: str) -> None:
    taken = _named_node(nodes, number)
    if taken is not None:
        raise ToolRefusal(f"{number} is already {str(taken.get('name') or taken.get('id'))} "
                          f"in this room: say another number for this {what}",
                          node=str(taken.get("id")))


def _plan_sampling(plan: Plan, name: str, args: Dict[str, Any], cat: Dict[str, Any],
                   tool: Dict[str, Any], section: Dict[str, Any],
                   document: Dict[str, Any], room_id: str,
                   nodes: Dict[str, Dict[str, Any]], edges: List[Dict[str, Any]],
                   tag: str) -> Plan:
    from s3dgraphy import sampling as lib

    number = str(args.get("number") or "").strip()
    observations = str(args.get("observations") or "").strip()

    if name == "record_sample":
        source_id, source_name = _sampling_source(section, cat, nodes,
                                                  args.get("unit"), args.get("area"))
        _free_number(nodes, number, "sample")
        wanted = {source_id}
        taken_by = []
        said_author = str(args.get("taken_by") or "").strip()
        if said_author:
            author = _author_or_refuse(nodes, said_author)
            taken_by = [str(author.get("id"))]
            wanted.add(str(author.get("id")))
        analysis = []
        if args.get("planned_analysis") not in (None, ""):
            term = match_term(cat, "em-sample-analysis", args.get("planned_analysis"))
            analysis = [{"concept": str(term["concept"]),
                         "label": str((term.get("labels") or {}).get("en") or "")}]
        not_measured = [q for q in str(args.get("not_measured") or "").replace(",", " ").split()
                        if q]
        weight = _quantity(args, "weight")
        volume = _quantity(args, "volume")
        material = str(args.get("material") or "").strip() or None

        def write(graph: Any) -> Any:
            return lib.add_sample(
                graph, number, sampled_from=[source_id],
                description=observations, taken_on=args.get("taken_on") or None,
                taken_by=taken_by, position=str(args.get("position") or "") or None,
                elevation=args.get("elevation"),
                orientation=str(args.get("orientation") or "") or None,
                weight=weight, volume=volume, not_measured=not_measured,
                material=material, planned_analysis=analysis,
                sampling_group=str(args.get("sampling_group") or "") or None,
                control=str(args.get("control_sample") or "").lower() in ("yes", "true", "si", "sì"),
                observations=observations or None)

        try:
            ops, replaced, _made = sampling_tools.write_with(write, nodes, edges, wanted)
        except sampling_tools.SamplingRefused as exc:
            raise ToolRefusal(str(exc)) from None
        plan.ops.extend(ops)
        for what in replaced:
            plan.escalate(what)
        said_control = {"en": "a control sample", "it": "campione di controllo"}
        slots = {lang: {"number": number, "unit": source_name,
                        "weight": f"{weight[0]} {weight[1]}" if weight else "",
                        "volume": f"{volume[0]} {volume[1]}" if volume else "",
                        "planned_analysis": (analysis[0]["label"] if analysis else ""),
                        "sampling_group": str(args.get("sampling_group") or ""),
                        "control": said_control[lang] if str(args.get("control_sample") or "").lower()
                        in ("yes", "true", "si", "sì") else "",
                        "observations": observations}
                 for lang in LANGUAGES}
        plan.readback = readbacks(tool, slots)
        plan.answer["sample"] = f"sample_{number}"
        return plan

    # ── a find, or a bag of them ────────────────────────────────────────────
    kind = str(args.get("kind") or "").strip()
    if kind not in ("SF", "RSF", "bag"):
        raise ToolRefusal("a find is an SF or an RSF; counted in a bag it is `bag`")
    unit = resolve_unit(section, cat, args.get("unit"), args.get("area"))
    container = str(args.get("container") or "").strip()
    from_container = str(args.get("from_container") or "").strip()

    if kind == "bag":
        if not container:
            raise ToolRefusal("a bag says its container: the number written on it "
                              "(`container`)")
        count = args.get("count")
        if count in (None, ""):
            raise ToolRefusal("a bag says how many: `count`")
        try:
            count = int(count)
        except (TypeError, ValueError):
            raise ToolRefusal("a count is a whole number") from None
        find_class = _term_key(cat, "em-find-class", args.get("find_class"))
        find_part = _term_key(cat, "em-find-part", args.get("find_part"))

        def write_bag(graph: Any) -> Any:
            return lib.add_count(graph, unit.id, container, count,
                                 find_class=find_class or None,
                                 find_part=find_part or None)

        try:
            ops, replaced, _made = sampling_tools.write_with(
                write_bag, nodes, edges, {unit.id})
        except sampling_tools.SamplingRefused as exc:
            raise ToolRefusal(str(exc)) from None
        plan.ops.extend(ops)
        for what in replaced:
            plan.escalate(what)
        counted = " ".join(x for x in (str(count), find_class, find_part) if x)
        slots = {lang: {"container": container, "unit": unit.name, "counts": counted,
                        "number": "", "object": "", "material": "",
                        "recovery_state": "", "from_container": ""}
                 for lang in LANGUAGES}
        plan.readback = readbacks(tool, slots)
        plan.answer["unit"] = unit.id
        return plan

    if not number:
        raise ToolRefusal("a find says its number, the one on its tag (`number`)")
    _free_number(nodes, number, "find")
    material, material_said = "", {lang: "" for lang in LANGUAGES}
    if args.get("material") not in (None, ""):
        term = match_term(cat, "iccd-ra-materia", args.get("material"))
        labels = term.get("labels") or {}
        # the ICCD vocabulary of materials speaks Italian: a tool that fell back
        # to the concept's IRI would read an address back to a person
        material = str(labels.get("en") or labels.get("it")
                       or next(iter(labels.values()), "") or term["concept"])
        material_said = {lang: str(labels.get(lang) or material) for lang in LANGUAGES}
    recovery = str(args.get("recovery_state") or "").strip()
    if recovery and recovery not in sampling_tools.RECOVERY_STATES:
        raise ToolRefusal("a find is left in situ or lifted: "
                          + ", ".join(sampling_tools.RECOVERY_STATES))
    # LO STATO DI RECUPERO È DI UN OGGETTO MOBILE. Un RSF è immobile per
    # definizione — rimesso intenzionalmente in un'unità stabile, uno spolium in
    # un muro —, e «RSF, prelevato» è una frase che il datamodel dichiara
    # impossibile. La libreria oggi non lo impedisce (`set_recovery_state`
    # controlla la parola, non la classe): finché l'invariante non sta là, sta
    # qui, dove qualcuno lo direbbe.
    if recovery and kind == "RSF":
        raise ToolRefusal("un RSF è fisso dov'è — rimesso intenzionalmente in "
                          "un'unità stabile —, quindi non si dice né in situ né "
                          "prelevato: lo stato di recupero è di un oggetto mobile")
    measurements = str(args.get("measurements") or "").strip()
    conservation = str(args.get("conservation_state") or "").strip()
    described = str(args.get("object") or "").strip()

    def write_find(graph: Any) -> Any:
        made = sampling_tools.make_find(
            graph, unit_id=unit.id, find_id=number, name=number,
            description=described or observations, node_type=kind,
            container=from_container)
        if material:
            sampling_tools.set_property(graph, number, "material_type", material)
        if measurements:
            sampling_tools.set_property(graph, number, "measurements", measurements)
        if conservation:
            sampling_tools.set_property(graph, number, "conservation_state", conservation)
        if recovery:
            lib.set_recovery_state(graph, number, recovery)
        return made

    try:
        ops, replaced, _made = sampling_tools.write_with(
            write_find, nodes, edges, {unit.id})
    except sampling_tools.SamplingRefused as exc:
        raise ToolRefusal(str(exc)) from None
    plan.ops.extend(ops)
    for what in replaced:
        plan.escalate(what)
    slots = {lang: {"number": number, "unit": unit.name, "object": described,
                    "material": material_said.get(lang) or material,
                    "recovery_state": recovery, "container": "", "counts": "",
                    "from_container": from_container}
             for lang in LANGUAGES}
    plan.readback = readbacks(tool, slots)
    plan.answer["find"] = number
    return plan


def _term_key(cat: Dict[str, Any], scheme: str, value: Any) -> str:
    """The KEY of a term of a closed vocabulary — what the graph carries."""
    if value in (None, ""):
        return ""
    term = match_term(cat, scheme, value)
    concept = str(term["concept"])
    return concept.rsplit("/", 1)[-1] if "/" in concept else concept


def plan_for(name: str, args: Dict[str, Any], *, section: Dict[str, Any],
             document: Dict[str, Any], room_id: str, person: str,
             reservations: Any = None, asset_store: Any = None,
             asset_homes: Any = None) -> Plan:
    """The plan of a PROPOSING tool. Raises :class:`ToolRefusal`."""
    cat = catalogue()
    tool = phrasebook_module.tool(name)
    if tool is None:
        raise ToolRefusal(f"{name!r} is not a tool of this node's phrasebook")
    if tool.get("status") != "available":
        raise ToolRefusal(str((tool.get("reason") or {}).get("en") or "not available"),
                          family=tool.get("family"), available=False,
                          reason=tool.get("reason") or {})
    for field in tool.get("fields") or []:
        if field.get("required") and args.get(field["name"]) in (None, ""):
            raise ToolRefusal(f"{name} needs `{field['name']}`")
    plan = Plan(tool)
    nodes, edges = _live(section)
    tag = _lang_tag(args)

    if name == "create_unit":
        label, node_type = _kind(cat, args.get("kind"))
        try:
            number = numbers_module.check_number(args.get("number"))
            area = numbers_module.check_area(args.get("area"))
        except numbers_module.NumberError as exc:
            raise ToolRefusal(str(exc)) from None
        taken = numbers_module.used_numbers(document, label, area)
        where = f" in area {area}" if area else ""
        if number in taken:
            raise ToolRefusal(f"{label} {number}{where} is already a unit of this room "
                              f"({taken[number]}): ask next_unit_number, or say "
                              f"another number", unit=taken[number])
        if reservations is not None:
            for record in reservations.alive(room_id, document):
                if (str(record.get("kind")) == label.upper()
                        and str(record.get("area") or "") == area
                        and record.get("number") == number
                        and str(record.get("person")) != person):
                    raise ToolRefusal(f"{label} {number}{where} is kept aside by "
                                      f"somebody else until they use it or let it go",
                                      holder=record.get("display") or record.get("person"))
        uid = _new_id()
        description = str(args.get("description") or "").strip()
        node: Dict[str, Any] = {"id": uid, "node_type": node_type,
                                "name": f"{label} {number}" + (f" — {area}" if area else ""),
                                "data": {"lang": tag}}
        if description:
            node["description"] = description
        plan.ops.append({"op": "add_node", "id": uid, "node": node})
        if area:
            place = next((n for n in nodes.values()
                          if n.get("node_type") == "LocationNodeGroup"
                          and str(n.get("name") or "").strip() == area), None)
            if place is None:
                pid = _new_id()
                plan.ops.append({"op": "add_node", "id": pid,
                                 "node": {"id": pid, "node_type": "LocationNodeGroup",
                                          "name": area,
                                          "data": {"level": "area", "lang": tag}}})
                place_id = pid
            else:
                place_id = str(place.get("id"))
            plan.ops.append(_edge_op(uid, "is_in_location", place_id))
        slots = {"kind": label, "number": number, "area": area, "description": description}
        plan.readback = readbacks(tool, {lang: slots for lang in LANGUAGES})
        plan.answer["unit"] = uid
        return plan

    if name in ("record_find", "record_sample"):
        return _plan_sampling(plan, name, args, cat, tool, section, document,
                              room_id, nodes, edges, tag)

    if name in ("describe_unit", "interpret_unit", "date_unit"):
        unit = resolve_unit(section, cat, args.get("unit"), args.get("area"))
        said: List[Tuple[str, Dict[str, str]]] = []
        for field in tool.get("fields") or []:
            target = field.get("correctable")
            if not target or args.get(field["name"]) in (None, ""):
                continue
            shown = _write_value(plan, cat, unit, target, args[field["name"]],
                                 nodes, edges, tag)
            if shown is not None:
                said.append((target, shown))
        if not said:
            if plan.answer.get("before"):
                raise ToolRefusal(f"{unit.name} already says exactly that: nothing to "
                                  f"propose")
            raise ToolRefusal(f"{name} needs at least one value to write")
        by_lang = {}
        for lang in LANGUAGES:
            slots = dict(unit.slots())
            slots["values"] = _values_sentence(cat, said, lang)
            for target, shown in said:
                slots[target] = shown.get(lang) or shown.get("en")
            by_lang[lang] = slots
        plan.readback = readbacks(tool, by_lang)
        plan.answer["unit"] = unit.id
        return plan

    if name in ("add_relation", "remove_relation"):
        unit = resolve_unit(section, cat, args.get("unit"), args.get("area"))
        other = resolve_unit(section, cat, args.get("other"), args.get("other_area"),
                             what="other unit")
        if unit.id == other.id:
            raise ToolRefusal("a relation is between two different units")
        rel = _choice(cat, "relations", args.get("relation"), "relation")
        edge_type = str(rel["edge_type"])
        source, target = ((other.id, unit.id) if rel.get("direction") == "swap"
                          else (unit.id, other.id))
        pairs = {(source, target)}
        if rel.get("direction") == "symmetric":
            pairs.add((target, source))
        there = [e for e in edges if _edge_type(e) == edge_type
                 and (str(e.get("source")), str(e.get("target"))) in pairs]
        if name == "add_relation":
            if there:
                raise ToolRefusal(f"{unit.name} {_words(rel, 'en')} {other.name} is "
                                  f"already recorded", edge=there[0].get("id"))
            plan.ops.append(_edge_op(source, edge_type, target))
        else:
            if not there:
                raise ToolRefusal(f"{unit.name} {_words(rel, 'en')} {other.name} is "
                                  f"not recorded in this room: nothing to remove")
            edge = there[0]
            plan.ops.append({"op": "remove_edge", "id": str(edge.get("id") or ""),
                             "edge_type": edge_type, "source": str(edge.get("source")),
                             "target": str(edge.get("target"))})
        by_lang = {lang: {"unit_name": unit.name, "other_name": other.name,
                          "relation": _words(rel, lang)} for lang in LANGUAGES}
        plan.readback = readbacks(tool, by_lang)
        return plan

    if name == "record_measurement":
        unit = resolve_unit(section, cat, args.get("unit"), args.get("area"))
        quantity = _choice(cat, "quantities", args.get("quantity"), "quantity")
        try:
            value = float(args.get("value"))
        except (TypeError, ValueError):
            raise ToolRefusal(f"a measurement is a number, not {args.get('value')!r}") from None
        allowed = next((f.get("values") for f in tool.get("fields") or []
                        if f["name"] == "units"), []) or []
        units_said = str(args.get("units") or "").strip()
        if units_said not in allowed:
            raise ToolRefusal(f"«{units_said}» is not a unit of measure here: one of "
                              f"{', '.join(allowed)}")
        point = str(args.get("point") or "").strip()
        pid = _new_id()
        data: Dict[str, Any] = {"property_type": quantity["id"], "units": units_said,
                                "lang": tag}
        if point:
            data["point"] = point
        shown_value = f"{value:g}"
        plan.ops.append({"op": "add_node", "id": pid,
                         "node": {"id": pid, "node_type": "property",
                                  "name": quantity["id"], "description": shown_value,
                                  "data": data}})
        plan.ops.append(_edge_op(unit.id, "has_property", pid))
        by_lang = {lang: {**unit.slots(), "quantity": _words(quantity, lang),
                          "value": shown_value, "units": units_said, "point": point}
                   for lang in LANGUAGES}
        plan.readback = readbacks(tool, by_lang)
        return plan

    if name == "attach_file":
        unit = resolve_unit(section, cat, args.get("unit"), args.get("area"))
        match = _SHA.match(str(args.get("object") or "").strip().lower())
        if not match:
            raise ToolRefusal("a file is named by its digest: 'sha256:<64 hex>'")
        ref = f"sha256:{match.group(2)}"
        held = asset_store.head(ref) if asset_store is not None else None
        if not held:
            raise ToolRefusal(f"{ref} is not in this node's bucket: deposit it first "
                              f"(POST /v1/rooms/{room_id}/objects), then attach it")
        if asset_homes is not None:
            home = asset_homes.home(ref)
            if home != room_id and room_id not in asset_homes.homes(ref):
                raise ToolRefusal(f"{ref} was deposited through another room"
                                  f"{' (' + home + ')' if home else ''}: attach it "
                                  f"there, or deposit it here")
        label = str(args.get("label") or "").strip()
        doc = next((n for n in nodes.values() if n.get("node_type") == "document"
                    and str((n.get("data") or {}).get("url") or "") == ref), None)
        if doc is not None:
            doc_id = str(doc.get("id"))
            if any(_edge_type(e) == "has_documentation" and str(e.get("source")) == unit.id
                   and str(e.get("target")) == doc_id for e in edges):
                raise ToolRefusal(f"{ref} is already attached to {unit.name}")
        else:
            doc_id = _new_id()
            node = {"id": doc_id, "node_type": "document",
                    "name": label or ref[:19], "data": {"url": ref, "lang": tag}}
            plan.ops.append({"op": "add_node", "id": doc_id, "node": node})
        plan.ops.append(_edge_op(unit.id, "has_documentation", doc_id))
        object_name = ref[:19] + "…"
        by_lang = {lang: {**unit.slots(), "object_name": object_name, "label": label}
                   for lang in LANGUAGES}
        plan.readback = readbacks(tool, by_lang)
        return plan

    if name == "delete_unit":
        unit = resolve_unit(section, cat, args.get("unit"), args.get("area"))
        props = _properties_of(unit.id, nodes, edges)
        gone = {unit.id} | {str(p.get("id")) for p in props}
        for e in edges:
            if str(e.get("source")) in gone or str(e.get("target")) in gone:
                plan.ops.append({"op": "remove_edge", "id": str(e.get("id") or ""),
                                 "edge_type": _edge_type(e),
                                 "source": str(e.get("source")),
                                 "target": str(e.get("target"))})
        for p in props:
            plan.ops.append({"op": "remove_node", "id": str(p.get("id"))})
        plan.ops.append({"op": "remove_node", "id": unit.id})
        plan.readback = readbacks(tool, {lang: unit.slots() for lang in LANGUAGES})
        return plan

    if name == "correct_value":
        unit = resolve_unit(section, cat, args.get("unit"), args.get("area"))
        entry = _choice(cat, "correctable", args.get("field"), "value of a unit")
        shown = _write_value(plan, cat, unit, entry["id"], args.get("value"),
                             nodes, edges, tag, must_exist=True)
        if shown is None:
            raise ToolRefusal(f"{unit.name} already says exactly that: nothing to change")
        before = (plan.answer.get("before") or {}).get(entry["id"], "")
        by_lang = {lang: {**unit.slots(), "field": _words(entry, lang),
                          "before": before, "value": shown.get(lang)}
                   for lang in LANGUAGES}
        plan.readback = readbacks(tool, by_lang)
        plan.risk = "delicate"
        return plan

    raise ToolRefusal(f"{name} is not a tool that proposes")


# ── the read tools ──────────────────────────────────────────────────────────

def unit_record(section: Dict[str, Any], cat: Dict[str, Any], unit: Unit,
                lang: str) -> Dict[str, Any]:
    nodes, edges = _live(section)
    rels = cat.get("relations") or []
    relations = []
    for e in edges:
        et, s, t = _edge_type(e), str(e.get("source")), str(e.get("target"))
        if unit.id not in (s, t):
            continue
        for rel in rels:
            if rel["edge_type"] != et:
                continue
            forward = rel["direction"] in ("forward", "symmetric")
            if (s == unit.id and forward) or (t == unit.id and rel["direction"] == "swap"):
                other = nodes.get(t if s == unit.id else s) or {}
                relations.append({"relation": rel["id"], "words": _words(rel, lang),
                                  "other": str(other.get("name") or other.get("id") or "")})
                break
    props = [{"property_type": _property_type(p),
              "value": str(p.get("description") or ""),
              "units": str((p.get("data") or {}).get("units") or "")}
             for p in _properties_of(unit.id, nodes, edges)]
    docs = []
    for e in edges:
        if _edge_type(e) == "has_documentation" and str(e.get("source")) == unit.id:
            d = nodes.get(str(e.get("target"))) or {}
            docs.append({"id": str(d.get("id") or ""), "name": str(d.get("name") or ""),
                         "url": str((d.get("data") or {}).get("url") or "")})
    return {"id": unit.id, "name": unit.name, "kind": unit.kind,
            "number": unit.number, "area": unit.area,
            "description": str(unit.node.get("description") or ""),
            "properties": props, "relations": relations, "attachments": docs}


def read_tool(name: str, args: Dict[str, Any], *, section: Dict[str, Any]) -> Dict[str, Any]:
    """The answer of a READ tool that needs only the study."""
    cat = catalogue()
    tool = phrasebook_module.tool(name) or {}
    lang = str(args.get("lang") or "en")[:2]
    lang = lang if lang in LANGUAGES else "en"

    if name == "open_unit":
        unit = resolve_unit(section, cat, args.get("unit"), args.get("area"))
        record = unit_record(section, cat, unit, lang)
        sentence = fill((tool.get("readback") or {}).get(lang, ""), unit.slots())
        if record["relations"]:
            sentence += " " + "; ".join(f"{unit.name} {r['words']} {r['other']}"
                                        for r in record["relations"]) + "."
        return {"unit": record, "readback": sentence}

    if name == "missing_fields":
        unit = resolve_unit(section, cat, args.get("unit"), args.get("area"))
        record = unit_record(section, cat, unit, lang)
        have = {p["property_type"] for p in record["properties"]}
        missing = []
        for entry in cat.get("correctable") or []:
            filled = (bool(record["description"]) if entry["target"] == "description"
                      else entry["id"] in have)
            if not filled:
                missing.append({"field": entry["id"], "words": _words(entry, lang),
                                "sheet_field": entry.get("sheet_field") or ""})
        if not record["relations"]:
            missing.append({"field": "relations",
                            "words": "rapporti stratigrafici" if lang == "it"
                            else "stratigraphic relations", "sheet_field": ""})
        sentence = fill((tool.get("readback") or {}).get(lang, ""),
                        {**unit.slots(), "missing": ", ".join(m["words"] for m in missing)})
        return {"unit": unit.id, "missing": missing, "readback": sentence}

    if name == "query_units":
        kind = str(args.get("kind") or "").strip()
        area = str(args.get("area") or "").strip()
        text = str(args.get("text") or "").strip().casefold()
        found = []
        for unit in units(section, cat):
            if kind and unit.kind.casefold() != kind.casefold():
                continue
            if area and unit.area != area:
                continue
            description = str(unit.node.get("description") or "")
            if text and text not in unit.name.casefold() and text not in description.casefold():
                continue
            found.append({"id": unit.id, "name": unit.name, "kind": unit.kind,
                          "number": unit.number, "area": unit.area,
                          "description": description[:200]})
        found.sort(key=lambda u: (u["area"], u["kind"],
                                  int(u["number"]) if str(u["number"]).isdigit() else 0))
        sentence = fill((tool.get("readback") or {}).get(lang, ""),
                        {"count": len(found), "kind": kind, "area": area})
        return {"count": len(found), "units": found, "readback": sentence}

    raise ToolRefusal(f"{name} is not a read tool of the study")


def risk_of_ops(ops: List[Dict[str, Any]], section: Optional[Dict[str, Any]]) -> Tuple[str, List[str]]:
    """The risk of GENERIC operations (propose_operations / apply_operations):
    removing anything, or changing a value already written, is delicate."""
    nodes, _edges = _live(section or {})
    why: List[str] = []
    for op in ops:
        verb = op.get("op")
        if verb in ("remove_node", "remove_edge"):
            why.append(f"{verb} {op.get('id') or op.get('node_id') or ''}".strip())
        elif verb == "update_field":
            node = nodes.get(str(op.get("node_id") or op.get("id") or "")) or {}
            field = str(op.get("field") or "")
            if field.startswith("data."):
                before = (node.get("data") or {}).get(field[5:])
            else:
                before = node.get(field)
            if op.get("remove") is True and before not in (None, ""):
                why.append(f"empties {field} of {node.get('id')}")
            elif before not in (None, "") and before != op.get("value"):
                why.append(f"changes {field} of {node.get('id')}")
        elif verb == "add_node":
            nid = str(op.get("id") or (op.get("node") or {}).get("id") or "")
            if nid in nodes:
                why.append(f"rewrites the node {nid}")
    return ("delicate" if why else "normal"), why
