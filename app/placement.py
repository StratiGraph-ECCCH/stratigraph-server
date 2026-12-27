"""La collocazione dichiarata promuove il documento a RM (MICRO del 29 dic 2026).

La porta REST di chi il grafo aperto non ce l'ha — StratiField, e chiunque passi
dal REST. EMStudio scrive la stessa cosa nel grafo vivo della stanza (un Annulla
solo, anche senza nodo); le due scritture danno lo stesso RM (`rm_id_for`) e la
stessa trasformazione (il suo id è fatto dei numeri, delle origini e dei
sensori, MICRO-COL1 punto 4).

**Il giudice non è qui.** Decide `s3dgraphy.api.space_admission` (MICRO-COL1):
in uno studio georiferito le quattro componenti misurate; in uno studio non
georiferito (sistema locale) scala e orizzontamento misurati, orientamento e
posizione misurati o dichiarati `arbitrary`. Questo modulo legge la stanza,
compone la trasformazione, chiede al giudice e scrive quello che la libreria
risponde. Le sole regole scritte qui sono di FORMA della dichiarazione, non di
ammissione: `control` resta del motore (la stessa porta della fotogrammetria),
e un `prior` senza sensore dice su che cosa si appoggia (E.D., 27 dic 2026,
00:12 — la stessa regola di EMStudio, `declaredEnough` in `place-model.ts`).

**Che cosa si scrive, caso per caso** (E.D., 26 dic 23:05 e 27 dic 00:12):

* ammessa → `promote_model_to_rm`: l'RM con la sua epoca, la trasformazione
  nuova; chi e quando sono i timbri di nascita della trasformazione;
* rifiutata, e l'RM non c'è → niente: il documento resta un documento, dov'era;
* rifiutata, e l'RM c'è già → la trasformazione nuova si scrive (è l'ultima
  aggiunta, quindi quella in vigore) SOLO se chi chiama conferma che il modello
  lascia lo Spazio: l'RM resta nel grafo con i suoi legami, nessun nodo e
  nessun arco si toglie, e il giudice da lì in poi risponde `refused` — chi
  disegna non lo mostra;
* ricollocare non eredita: una componente non detta è «non lo so» (regola del
  25 dic), perché la trasformazione nuova porta solo quello che è stato detto.
"""

from __future__ import annotations

import copy
from typing import Any, Dict, List, Optional, Tuple

#: Come questa porta si chiama SUL FILO (`source` delle operazioni annunciate):
#: il nome della porta, come `rest` e `photogrammetry`.
PLACEMENT_SOURCE = "placement"

#: Il nome della trasformazione scritta da questa porta: lo stesso di EMStudio
#: (`placementTransform` in `place-model.ts`), perché la forma sia una.
TRANSFORM_NAME = "Registration (placed by hand)"

#: «su che cosa si appoggia» una componente data a mano, nelle parole di
#: EMStudio: `model` = combacia con un modello o un rilievo già collocato
#: (quale: `on`), `known` = «so dove sta» (come: `how`).
RESTS = ("model", "known")


class PlacementError(ValueError):
    """Una richiesta che non si può nemmeno giudicare: `status` e `detail`."""

    def __init__(self, status: int, detail: Any) -> None:
        super().__init__(str(detail))
        self.status = status
        self.detail = detail


# ── la stanza, viva, come grafo di s3Dgraphy ─────────────────────────────────

def section_of(document: Dict[str, Any], node_id: str) -> Optional[str]:
    """La sezione (il grafo del contenitore) dove vive ``node_id``, o None."""
    from s3dgraphy.crdt import live_nodes

    for gid, section in (document.get("graphs") or {}).items():
        if not isinstance(section, dict):
            continue
        try:
            if any(n.get("id") == node_id for n in live_nodes(section)):
                return str(gid)
        except Exception:                    # un membro che non è un grafo
            continue
    return None


def live_graph(document: Dict[str, Any], graph_id: str) -> Any:
    """Il grafo ``graph_id`` della stanza come lo legge la libreria, SENZA le
    tombe: un nodo cancellato non conta per il giudice, come non conta per chi
    disegna (`live_nodes` / `live_edges`, le letture del CRDT)."""
    from s3dgraphy.crdt import live_edges, live_nodes
    from s3dgraphy.importer.emjson_importer import parse_emjson

    doc = copy.deepcopy(document)
    section = (doc.get("graphs") or {}).get(graph_id) or {}
    section["nodes"] = live_nodes(section)
    section["edges"] = live_edges(section)
    doc["graphs"] = {graph_id: section}
    doc["active_graph_id"] = graph_id
    graph, _warnings = parse_emjson(doc)
    return graph


def _node(graph: Any, node_id: Optional[str]) -> Any:
    return graph.find_node_by_id(node_id) if node_id else None


def _edges(graph: Any) -> List[Any]:
    return list(getattr(graph, "edges", None) or [])


def model_of(graph: Any, document_id: str, model_id: Optional[str]) -> str:
    """Il modello 3D del documento: quello nominato, o il suo unico 3D.

    La stessa lettura di `promote_model_to_rm` (il documento →
    `has_linked_resource` → la risorsa con `resource_type` `3d_model`), fatta
    qui perché serve anche quando il giudice rifiuta e la libreria non arriva a
    cercarlo: per sapere se l'RM c'è già.
    """
    if model_id:
        if _node(graph, model_id) is None:
            raise PlacementError(404, f"{model_id!r} is not a node of this room")
        return model_id
    found = [e.edge_target for e in _edges(graph)
             if getattr(e, "edge_type", None) == "has_linked_resource"
             and e.edge_source == document_id
             and ((getattr(_node(graph, e.edge_target), "data", None) or {})
                  .get("resource_type") == "3d_model")]
    if len(found) != 1:
        raise PlacementError(
            422, f"the document {document_id!r} holds {len(found)} 3D models: "
                 f"say which one (`model_id`)")
    return found[0]


def epochs_of(graph: Any, rm_id: str) -> List[str]:
    """Le epoche di un RM: `Epoca → has_representation_model → RM` (il verso
    del datamodel) e, scritto prima, `RM → has_first_epoch → Epoca`."""
    out: List[str] = []
    for e in _edges(graph):
        kind = getattr(e, "edge_type", None)
        if (kind == "has_representation_model" and e.edge_target == rm_id
                and getattr(_node(graph, e.edge_source), "node_type", None) == "EpochNode"):
            out.append(e.edge_source)
        elif kind == "has_first_epoch" and e.edge_source == rm_id:
            out.append(e.edge_target)
    return list(dict.fromkeys(out))


# ── la dichiarazione ─────────────────────────────────────────────────────────

def short_of_words(component: str, said: Dict[str, Any]) -> Optional[str]:
    """Perché una componente `prior` senza sensore non dice abbastanza, o None.

    La regola di E.D. (27 dic, 00:12): una collocazione a mano vale come misura
    quando chi colloca dichiara su che cosa si è appoggiato. Con un sensore lo
    dice il sensore; senza, lo dicono le sue parole. Identica a `declaredEnough`
    di EMStudio, perché le due porte accettino le stesse dichiarazioni.
    """
    if said.get("origin") != "prior" or said.get("sensor"):
        return None
    rests = said.get("rests")
    how = str(said.get("how") or "").strip()
    if rests == "model":
        if said.get("on"):
            return None
        return (f"{component}: «it matches a model already placed» needs which "
                f"one (`on`)")
    if how:
        return None
    return (f"{component}: a `prior` with no sensor is a measure only when it "
            f"says what it rests on — `rests` `model` with `on`, or the words "
            f"in `how`")


def placement_words(declared: Dict[str, Dict[str, Any]],
                    name_of=lambda i: i) -> str:
    """La descrizione della trasformazione: su che cosa si appoggia ogni
    componente detta, con le parole di chi colloca COME LE HA SCRITTE.

    La stessa frase di `placementWords` in EMStudio (`place-model.ts`), parola
    per parola: la stessa dichiarazione, scritta da una porta o dall'altra, si
    rilegge uguale.
    """
    from s3dgraphy.photogrammetry.delta import PLACEMENT_COMPONENTS

    parts: List[str] = []
    for c in PLACEMENT_COMPONENTS:
        x = declared.get(c) or {}
        if not x.get("origin"):
            continue
        w = f"{c}: {x['origin']}"
        if x.get("sensor"):
            w += f" ({x['sensor']})"
        if x.get("rests") == "model" and x.get("on"):
            w += f" — matches {name_of(x['on'])} [{x['on']}], already placed"
        elif x.get("rests") == "known":
            w += " — I know where it is"
        how = str(x.get("how") or "").strip()
        if how:
            w += f": «{how}»"
        parts.append(w)
    return ("placed by hand · " + "; ".join(parts) if parts
            else "placed by hand · nothing declared")


def transform_id_for(model_id: str, transform: Any) -> str:
    """L'id della trasformazione come lo fa `promote_model_to_rm` (MICRO-COL1
    punto 4): i numeri, le origini, i sensori.

    Serve SOLO quando il giudice rifiuta la ricollocazione di un RM e la
    libreria non scrive niente: la trasformazione si scrive allora da qui, e
    deve avere lo stesso id che le avrebbe dato la libreria (e che le dà
    EMStudio, `placementTransformId`). Una copia della formula — il test
    `test_l_id_della_trasformazione_e_quello_della_libreria` la tiene uguale,
    e il referto chiede alla libreria una funzione pubblica che la sostituisca.
    """
    from s3dgraphy.contract.core import stable_id

    params = (transform.rotation, transform.translation, transform.scale,
              transform.crs)
    stated = tuple(sorted(transform.origins.items(), key=lambda kv: kv[0]))
    return stable_id("registration", model_id, "placed", repr(params),
                     repr(stated), repr(sorted(transform.sensors.items())))


def chosen_again_id(document: Dict[str, Any], graph_id: str, graph: Any,
                    model_id: str, rm_id: str, tid: str) -> Optional[str]:
    """L'id da dare a una collocazione SCELTA DI NUOVO, o None.

    L'id della trasformazione è fatto del suo contenuto (MICRO-COL1 punto 4):
    la stessa collocazione scritta una seconda volta è lo stesso nodo, e il
    CRDT la fonde tenendo la prima nascita. Ma la collocazione in vigore è
    l'ULTIMA aggiunta (E.D., 25 dic): ricollocare un RM con una collocazione
    identica a una di prima, dopo un'altra, non la rimetterebbe in vigore — la
    risposta direbbe «si mostra» e il giudice continuerebbe a leggere l'altra.
    Misurato dal test `test_rm_ricollocato_male_…` prima di questa funzione.

    Allora si fa come «Torna a questa» di EMStudio (`goBackDelta`,
    `nextRegistrationIdOf` in `place-model.ts`): una copia con l'id
    `<rm>-registration-<n>`, n uno più di quelli mai scritti (anche cancellati:
    un id non si riusa), nata adesso e quindi in vigore.
    """
    import s3dgraphy.api as em

    if _node(graph, tid) is None:
        return None
    if em.space_admission(graph, model_id).get("transform_id") == tid:
        return None                          # è già quella in vigore
    import re
    pattern = re.compile(rf"^{re.escape(rm_id)}-registration(?:-(\d+))?$")
    n = 0
    section = (document.get("graphs") or {}).get(graph_id) or {}
    for node in section.get("nodes") or []:
        m = pattern.match(str(node.get("id") or ""))
        if m:
            n = max(n, int(m.group(1) or 0))
    return f"{rm_id}-registration-{n + 1}"


def _renamed(delta: Dict[str, Any], old: str, new: str) -> Dict[str, Any]:
    """Il delta con la trasformazione ``old`` chiamata ``new``."""
    nodes = []
    for node in delta.get("nodes") or []:
        if node.get("id") == old:
            node = {**node, "id": new}
        nodes.append(node)
    edges = []
    for edge in delta.get("edges") or []:
        if old in (edge.get("source"), edge.get("target")):
            source = new if edge.get("source") == old else edge.get("source")
            target = new if edge.get("target") == old else edge.get("target")
            edge = {**edge, "source": source, "target": target,
                    "id": f"{source}__{edge.get('edge_type')}__{target}"}
        edges.append(edge)
    return {**delta, "nodes": nodes, "edges": edges}


def build_transform(declared: Dict[str, Dict[str, Any]], numbers: Dict[str, Any],
                    words: str) -> Any:
    """La `RegistrationTransformNode` della collocazione, con le sole origini
    dette (ricollocare non eredita: il resto è «non lo so»)."""
    import s3dgraphy.api as em
    from s3dgraphy.nodes.georeferencing_node import GeoreferencingError

    origins = {f"{c}_origin": (x or {}).get("origin")
               for c, x in declared.items() if (x or {}).get("origin")}
    sensors = {c: x["sensor"] for c, x in declared.items()
               if (x or {}).get("sensor")}
    try:
        transform = em.registration_transform(
            "placement", name=TRANSFORM_NAME,
            rotation=numbers.get("rotation"),
            translation=numbers.get("translation"),
            scale=numbers.get("scale") if numbers.get("scale") is not None else 1.0,
            crs=numbers.get("crs"), rms=numbers.get("rms"),
            residuals=numbers.get("residuals"),
            sensors=sensors or None, **origins)
    except (GeoreferencingError, ValueError, TypeError) as exc:
        raise PlacementError(422, f"the placement cannot be written: {exc}") from None
    transform.description = words
    return transform


# ── il gesto ─────────────────────────────────────────────────────────────────

def plan(document: Dict[str, Any], document_id: str, *,
         declared: Dict[str, Dict[str, Any]], numbers: Dict[str, Any],
         model_id: Optional[str], epoch: Any, author: Optional[str], at: str,
         leaves_view: bool) -> Tuple[Dict[str, Any], List[Dict[str, Any]], Optional[str]]:
    """``(risposta, operazioni, graph_id)``: che cosa dire e che cosa scrivere.

    Non scrive: le operazioni vanno alla stanza per la porta di sempre
    (`ws.apply_from_connector`). Solleva `PlacementError` per una richiesta che
    non si può giudicare (404, 422) e per un rifiuto del giudice (422, o 409
    per un RM che lascerebbe lo Spazio senza conferma), con il corpo del
    rifiuto in ``detail``.
    """
    import s3dgraphy.api as em
    from s3dgraphy.photogrammetry.delta import rm_id_for

    from .photogrammetry import delta_to_ops

    graph_id = section_of(document, document_id)
    if graph_id is None:
        raise PlacementError(404, f"no document {document_id!r} in this room")
    graph = live_graph(document, graph_id)
    doc = _node(graph, document_id)
    if getattr(doc, "node_type", None) != "document":
        raise PlacementError(404, f"{document_id!r} is not a document "
                                  f"(it is a {getattr(doc, 'node_type', None)!r})")
    short = [why for c, x in declared.items()
             if (why := short_of_words(c, x or {}))]
    for c, x in declared.items():
        on = (x or {}).get("on")
        if on and _node(graph, on) is None:
            short.append(f"{c}: `on` {on!r} is not a node of this room")
    if short:
        raise PlacementError(422, "; ".join(short))
    model = model_of(graph, document_id, model_id)
    rm_id = rm_id_for(model)
    rm_there = _node(graph, rm_id) is not None

    def name_of(node_id: str) -> str:
        return str(getattr(_node(graph, node_id), "name", "") or node_id)

    words = placement_words(declared, name_of)
    transform = build_transform(declared, numbers, words)
    admission = em.space_admission(graph, transform=transform)

    def answer(**more: Any) -> Dict[str, Any]:
        return {"verdict": admission.get("verdict"),
                "system": admission.get("system"),
                "state": admission.get("state"),
                "epsg": admission.get("epsg"),
                "placement": admission.get("placement"),
                "missing": admission.get("missing") or [],
                "signals": admission.get("signals") or [],
                "message": admission.get("message"),
                "document_id": document_id, "model_id": model,
                "rm_id": rm_id if rm_there else None,
                "words": words, "admission": admission, **more}

    if admission.get("verdict") != "admitted":
        if not rm_there:
            # un documento che non passa resta un documento, dov'era
            raise PlacementError(422, answer(
                written=False, shown=False,
                why="the judge refused: the document stays a document, "
                    "nothing was written"))
        # chi disegna lo mostra adesso? (il giudice, sull'RM com'è)
        in_view = em.space_admission(graph, rm_id).get("verdict") != "refused"
        if in_view and not leaves_view:
            raise PlacementError(409, answer(
                written=False, shown=True,
                why=f"{rm_id} is in the Space now, and this placement would "
                    f"take it out (it stays in the graph with its links). "
                    f"Send `leaves_view: true` to place it all the same"))
        # l'RM ricollocato male: la trasformazione nuova, l'ultima aggiunta, e
        # nient'altro — nessun nodo e nessun arco si toglie
        tid = transform_id_for(model, transform)
        again = chosen_again_id(document, graph_id, graph, model, rm_id, tid)
        tid = again or tid
        transform.node_id = tid
        payload = transform.to_dict()
        payload["node_type"] = payload.pop("type")
        payload["data"] = {**(payload.get("data") or {}),
                           "created_by": author, "created_at": at}
        ops = delta_to_ops({"nodes": [payload], "edges": [{
            "id": f"{model}__has_registration_transform__{tid}",
            "source": model, "target": tid,
            "edge_type": "has_registration_transform"}]})
        return (answer(written=True, shown=False, placed=False,
                       transform_id=tid, epoch_id=None, chosen_again=bool(again),
                       placed_by=author, placed_at=at,
                       why=f"{rm_id} placed again without what it needs: it "
                           f"stays in the graph with its links and leaves the "
                           f"Space"), ops, graph_id)

    # ammessa: la promozione della libreria. Un RM che c'è già tiene la sua
    # epoca, se chi chiama non ne nomina un'altra
    old_epochs = epochs_of(graph, rm_id) if rm_there else []
    if epoch is None and old_epochs:
        epoch = old_epochs[0]
    result = em.promote_model_to_rm(graph, transform=transform,
                                    document_id=document_id, model_id=model,
                                    author=author, at=at, epoch=epoch)
    if not result.get("ok"):
        raise PlacementError(422, answer(written=False, shown=False,
                                         why=result.get("message")))
    delta = result.get("delta") or {}
    tid = result.get("transform_id")
    again = (chosen_again_id(document, graph_id, graph, model, rm_id, tid)
             if rm_there and tid else None)
    if again:
        delta = _renamed(delta, tid, again)
        tid = again
    ops = delta_to_ops(delta)
    new_epoch = result.get("epoch_id")
    for old in old_epochs:
        if new_epoch and old != new_epoch:
            # l'epoca scelta ora sostituisce quella di prima (come fa EMStudio)
            for e in _edges(graph):
                if ((e.edge_source == old and e.edge_target == rm_id
                     and e.edge_type == "has_representation_model")
                        or (e.edge_source == rm_id and e.edge_target == old
                            and e.edge_type == "has_first_epoch")):
                    ops.append({"op": "remove_edge", "id": e.edge_id,
                                "source": e.edge_source, "target": e.edge_target,
                                "edge_type": e.edge_type})
    return (answer(written=True, shown=True, placed=bool(result.get("placed")),
                   rm_id=result.get("rm_id"), created=not rm_there,
                   transform_id=tid, chosen_again=bool(again),
                   epoch_id=new_epoch, placed_by=author, placed_at=at,
                   warnings=list(result.get("warnings") or []),
                   why=result.get("message")), ops, graph_id)
