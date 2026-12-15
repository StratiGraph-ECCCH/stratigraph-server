"""«Da fare»: un promemoria della stanza, che non entra nel grafo.

Decisione di E.D. del 15 dicembre 2026 (razionale delle cinque decisioni,
punto 3): «ispezionare la sezione est prima di continuare», «scavo fermato alle
16:30 per pioggia» sono cose da fare, non documentazione dello scavo. Il grafo
resta la documentazione del sito: **una cosa da fare organizza il lavoro, non
documenta un'unità**, e un nodo in più nel grafo la farebbe finire in un
export, in una proiezione RDF, in un deliverable.

Si appoggia alla chat della stanza, che esiste già e che è fatta della stessa
materia: nodi **volatili** (`aux_volatile: chat`), che il confine della
pubblicazione lascia fuori per costruzione. Un «da fare» è un messaggio con tre
cose in più — a che unità si riferisce, per quando, e se è fatto — e si spunta
cambiando un campo, non cancellando: chi legge domani vuole sapere che quella
cosa era da fare ed è stata fatta.

Quando la frase porta anche un'osservazione («scheletro visibile sul bordo
ovest, da scavare domani»), l'osservazione va nella scheda dell'unità e il «da
fare» resta qui: sono due atti diversi, e separarli è la ragione per cui questo
modulo esiste invece di una casella `note` da qualche parte.
"""

from __future__ import annotations

import re
import uuid
from typing import Any, Dict, List, Optional

from s3dgraphy import crdt as em_crdt

from .conversation import INJECTOR, NODE_TYPE, SAID, VOLATILE_KEY, _sections

#: Che un messaggio sia un promemoria, e le tre cose che lo rendono tale.
TODO = "todo"
ABOUT = "todo_about"
DUE = "todo_due"
DONE = "todo_done"

_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class TodoRefused(ValueError):
    """Un promemoria che non si può scrivere, con la frase che dice perché."""


def new_id() -> str:
    return f"todo-{uuid.uuid4().hex[:12]}"


def write_ops(text: str, *, node_id: str, about: str = "", due: str = "",
              author: Optional[str] = None) -> List[Dict[str, Any]]:
    """Le operazioni che scrivono un «da fare». Una sola, in realtà: nasce
    intero, perché un promemoria a metà non è un promemoria."""
    said = str(text or "").strip()
    if not said:
        raise TodoRefused("un «da fare» dice che cosa c'è da fare")
    when = str(due or "").strip()
    if when and not _DATE.match(when):
        raise TodoRefused(f"la data è YYYY-MM-DD, non {when!r}")
    data: Dict[str, Any] = {SAID: said, VOLATILE_KEY: INJECTOR, TODO: True,
                            DONE: False}
    if about:
        data[ABOUT] = str(about)
    if when:
        data[DUE] = when
    op: Dict[str, Any] = {"op": "add_node",
                          "node": {"id": node_id, "node_type": NODE_TYPE,
                                   "name": "", "data": data}}
    if author:
        op["author"] = author
    return [op]


def tick_ops(node_id: str, done: bool = True) -> List[Dict[str, Any]]:
    """Spuntarlo è cambiare un campo, non cancellare: domani qualcuno vorrà
    sapere che c'era da farlo ed è stato fatto."""
    return [{"op": "update_field", "node_id": str(node_id),
             "field": f"data.{DONE}", "value": bool(done)}]


def is_todo(node: Dict[str, Any]) -> bool:
    data = node.get("data")
    return (isinstance(data, dict) and data.get(VOLATILE_KEY) == INJECTOR
            and bool(data.get(TODO)))


def todos(document: Dict[str, Any], *, open_only: bool = False,
          about: str = "") -> List[Dict[str, Any]]:
    """I promemoria della stanza, i più vecchi per primi."""
    out: List[Dict[str, Any]] = []
    for section in _sections(document):
        for node in section.get("nodes") or []:
            if not is_todo(node) or em_crdt.is_removed(node):
                continue
            data = node.get("data") or {}
            riga = {"id": str(node.get("id")), "said": str(data.get(SAID) or ""),
                    "about": str(data.get(ABOUT) or "") or None,
                    "due": str(data.get(DUE) or "") or None,
                    "done": bool(data.get(DONE)),
                    "at": data.get("created_at"), "by": data.get("created_by"),
                    "graph_id": section.get("graph_id")}
            if open_only and riga["done"]:
                continue
            if about and riga["about"] != about:
                continue
            out.append(riga)
    out.sort(key=lambda t: (t["at"] or "", t["id"]))
    return out


def count(document: Dict[str, Any]) -> Dict[str, int]:
    tutti = todos(document)
    aperti = [t for t in tutti if not t["done"]]
    return {"todos": len(tutti), "open": len(aperti)}
