"""IL GUIDATORE — la seconda metà: un nodo consegna all'altro quello che gli manca.

E.D., 23 dicembre 2026 (MICRO «il guidatore della sincronizzazione»). La prima
metà esisteva già: l'inventario di una stanza, la domanda «di questi digest
quali hai?» (`POST /v1/sync/ask`), l'algebra delle quattro famiglie
(`app/reconcile.py`) e il piano (`GET …/sync-plan`). Qui c'è la chiamata con
cui la differenza diventa un trasferimento.

════════════════════════════════════════════════════════════════════════════════
## L'ORDINE: BYTE → CORPUS → STANZA

Non è un dettaglio ed è scritto nel disegno (§4, e `docs/SYNC-FIELD-TO-CLOUD.md`
§2.4): **prima i byte**, poi la sezione di corpus con diritti e provenienza,
**poi il grafo** che cita i digest. Un nodo del grafo che punta a byte che
nessuno ha è un'affermazione falsa visibile a tutti nella stanza; dei byte che
nessuno cita sono soltanto un oggetto orfano, che non fa danno.

L'ordine non è affidato alla buona educazione di chi manda: la porta della
stanza (`POST /v1/sync/room`) **rifiuta** un documento che cita digest che il
ricevente non tiene, a meno che chi manda non li dichiari assenti anche da sé
(`absent`) — i «nowhere», che non si inventano e non bloccano il resto.

## NESSUN REGISTRO DEI TRASFERIMENTI

È la proprietà che costa di più da difendere e vale di più. Lo stato è la
differenza fra i due inventari, e si chiede quando serve: il guidatore bussa,
manda la differenza, e alla fine bussa di nuovo per dire che cosa è rimasto.
Un trasferimento interrotto a metà si rilancia e riprende dalla differenza
perché la differenza si ricalcola invece di ricordarsela. Un registro sarebbe
un secondo posto dove si scrive la verità, ed è precisamente il genere di
posto che un giorno dichiara verde un file che non è arrivato.

Quello che QUESTO modulo tiene su disco è la **politica** — se l'automatismo è
acceso, verso quale pari, per quali stanze (`sync-auto.json`, accanto ai
pari). È una decisione dell'operatore su che cosa fare, non un resoconto di
che cosa è stato fatto, e non può dire niente su quale file sia arrivato.

## IL GRAFO VIAGGIA COME DOCUMENTO, E SI FONDE COME NODI

La decisione D1 del documento di sincronizzazione (documenti o operazioni?) si
prende qui, per la coppia campo → istituzionale, e si prende **documenti**,
perché è la sola compatibile con «nessun registro»: spedire operazioni vuole un
cursore per pari, cioè precisamente il registro che non si tiene. Il prezzo,
dichiarato là, è che si perde l'ordine fine di chi ha fatto che cosa quando —
ma non si perde CHI: ogni nodo porta i suoi timbri editoriali
(`created_by`, `field_clocks`…), e la fusione li conserva.

La fusione è quella della libreria e non una seconda risposta a «chi vince»:
`s3dgraphy.crdt.merge_payloads` — OR-Set per la presenza, LWW per campo con i
timbri come orologi — applicata nodo per nodo **sul dizionario** della
sezione, che è la forma in cui la stanza tiene il suo documento e su cui
`em.apply_op` lavora. Non passa da `Container` (misurato il 24 dic: caricare
e riscrivere un em.json vero aggiunge un nodo `geo_position` e riscrive 58
nodi su 142 anche fondendo un documento con se stesso). Gli archi si
riconoscono dalla terna (sorgente, tipo, destinazione) e portano le proprie
lapidi, come in `container._merge_graph_into`.

## LA PORTA È LA FIRMA

Le tre porte di consegna stanno su `v1_public` accanto a `/v1/sync/ask`, per
la stessa ragione: un nodo che consegna non ha nessuno che digiti una
password, e parla con la chiave che ha già (`transfer.sealed`/`opened`).

**Niente numero che non si ripete, e si dice perché.** Il docstring di
`/v1/sync/ask` lo prometteva «il giorno in cui una busta firmata ordinerà un
trasferimento». Una consegna non ordina niente: PORTA un contenuto che si
verifica da sé. I byte devono avere esattamente il digest scritto nella busta
firmata, altrimenti si rifiutano; una sezione di corpus e un documento si
fondono per UUID con una fusione idempotente e commutativa, quindi rimandare
una busta vecchia è come consegnarla in ritardo — i timbri più nuovi già
presenti vincono, e una lapide più nuova non si disfa. Rigiocare non sposta
niente che la consegna originale non avesse già spostato.
"""

from __future__ import annotations

import json
import pathlib
import time
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from . import reconcile

#: Le tre parole delle buste. Ognuna apre una porta sola: `transfer.opened`
#: controlla il formato contro quello che la PORTA si aspetta, mai contro
#: quello che la busta dice di essere.
BYTES = "stratigraph-sync-bytes"
CORPUS = "stratigraph-sync-corpus"
ROOM = "stratigraph-sync-room"

#: Dove viaggia la busta quando il corpo della richiesta sono i byte.
ENVELOPE_HEADER = "X-EM-Envelope"

#: Ogni quanto l'automatismo bussa, se nessuno dice altro. Cinque minuti: un
#: pari che torna raggiungibile riceve entro poco, e un pari che non risponde
#: costa un tentativo ogni cinque minuti, non un ciclo stretto.
AUTO_EVERY = 300


# ══════════════════════════════════════════════════════════════════════════════
# LA FUSIONE DEL GRAFO — sul dizionario, nodo per nodo
# ══════════════════════════════════════════════════════════════════════════════

def _edge_key(edge: Dict[str, Any]) -> Tuple[str, str, str]:
    return (str(edge.get("source") or ""), str(edge.get("edge_type") or ""),
            str(edge.get("target") or ""))


def merge_section(mine: Dict[str, Any], theirs: Dict[str, Any]) -> Dict[str, int]:
    """Fonde la sezione `theirs` dentro `mine`, sul posto. Conta che cosa è cambiato.

    Nodi: lo stesso id è lo stesso nodo, e le due versioni le fonde
    `crdt.merge_payloads`; un nodo nuovo entra com'è, con i SUOI timbri (mai
    ritimbrato da chi fonde: la regola AUDIT1 per il lavoro che arriva da
    altrove). Archi: la terna è l'identità, e una lapide più nuova vince.
    Un nodo che non cambia non si riscrive, così fondere due volte la stessa
    cosa non sposta un byte del documento.
    """
    from s3dgraphy import crdt

    counts = {"added_nodes": 0, "merged_nodes": 0, "changed_nodes": 0,
              "added_edges": 0, "changed_edges": 0}
    nodes = mine.setdefault("nodes", [])
    where = {str(n.get("id")): i for i, n in enumerate(nodes) if isinstance(n, dict)}
    for node in theirs.get("nodes") or []:
        if not isinstance(node, dict) or not node.get("id"):
            continue
        key = str(node["id"])
        if key not in where:
            nodes.append(json.loads(json.dumps(node)))
            where[key] = len(nodes) - 1
            counts["added_nodes"] += 1
            continue
        counts["merged_nodes"] += 1
        current = nodes[where[key]]
        outcome = crdt.merge_payloads(current, node)
        if crdt.canonical(outcome.payload) != crdt.canonical(current):
            nodes[where[key]] = outcome.payload
            counts["changed_nodes"] += 1

    edges = mine.setdefault("edges", [])
    by_key = {_edge_key(e): e for e in edges if isinstance(e, dict)}
    ids = {str(e.get("id")) for e in edges if isinstance(e, dict)}
    for edge in theirs.get("edges") or []:
        if not isinstance(edge, dict):
            continue
        key = _edge_key(edge)
        if key in by_key:
            ours = by_key[key]
            a = crdt.Clock.from_dict((ours.get("attributes") or {}).get(crdt.REMOVED_KEY))
            b = crdt.Clock.from_dict((edge.get("attributes") or {}).get(crdt.REMOVED_KEY))
            if not a.stamped and not b.stamped:
                continue
            mark = crdt.newer(a, b).as_dict()
            attrs = ours.setdefault("attributes", {})
            if attrs.get(crdt.REMOVED_KEY) != mark:
                attrs[crdt.REMOVED_KEY] = mark
                counts["changed_edges"] += 1
            continue
        copy = json.loads(json.dumps(edge))
        edge_id = str(copy.get("id") or "")
        while edge_id in ids:
            edge_id = f"{edge_id}_merged"
        copy["id"] = edge_id
        edges.append(copy)
        by_key[key] = copy
        ids.add(edge_id)
        counts["added_edges"] += 1
    return counts


def merge_document(target: Dict[str, Any], incoming: Dict[str, Any]) -> Dict[str, Any]:
    """Fonde il documento di una stanza dentro un altro, sul posto.

    Un grafo che il ricevente non ha entra intero (con la sua disposizione); un
    grafo che hanno tutti e due si fonde con `merge_section`. L'intestazione e
    il grafo attivo restano quelli del ricevente: sono fatti della SUA copia.
    """
    out: Dict[str, Any] = {"added_graphs": [], "merged_graphs": [],
                           "added_nodes": 0, "merged_nodes": 0, "changed_nodes": 0,
                           "added_edges": 0, "changed_edges": 0}
    mine = target.setdefault("graphs", {})
    for gid, section in (incoming.get("graphs") or {}).items():
        if not isinstance(section, dict):
            continue
        if gid not in mine:
            mine[gid] = json.loads(json.dumps(section))
            out["added_graphs"].append(gid)
            out["added_nodes"] += len(section.get("nodes") or [])
            out["added_edges"] += len(section.get("edges") or [])
            continue
        counts = merge_section(mine[gid], section)
        out["merged_graphs"].append(gid)
        for k, v in counts.items():
            out[k] += v
    return out


def document_changed(report: Dict[str, Any]) -> bool:
    return bool(report.get("added_graphs") or report.get("added_nodes")
                or report.get("changed_nodes") or report.get("added_edges")
                or report.get("changed_edges"))


def cited_and_missing(cited: Iterable[str], here: Callable[[str], Any],
                      absent: Iterable[str]) -> List[str]:
    """I digest che il documento cita, che qui non ci sono, e che chi manda NON
    ha dichiarato assenti anche da sé. Vuoto: l'ordine è stato rispettato."""
    excused = {str(r) for r in absent or []}
    out = []
    for ref in sorted({str(r) for r in cited if r}):
        if ref in excused:
            continue
        try:
            there = here(ref) is not None
        except Exception:          # noqa: BLE001 — uno store muto non ce l'ha
            there = False
        if not there:
            out.append(ref)
    return out


# ══════════════════════════════════════════════════════════════════════════════
# IL GUIDATORE — chi manda
# ══════════════════════════════════════════════════════════════════════════════
#
# Prende due cose astratte, e per questo si prova senza due nodi accesi:
#
# * la FONTE: `inventory()`, `read(ref)`, `corpus_slice(refs)`, `room_record()`
#   — dentro il server sono gli store locali; nello script di prova sono le
#   rotte di un nodo raggiunto con un token;
# * il TRASPORTO: `ask(refs)`, `send_bytes(...)`, `send_corpus(section)`,
#   `send_room(record)` — ognuno torna `(risposta, perché_no)`.

def drive(source: Any, transport: Any, *, room_id: str,
          clock: Callable[[], float] = time.monotonic) -> Dict[str, Any]:
    """Una stanza consegnata a un pari. Restituisce il resoconto, misurato.

    Si ferma al primo gradino che non riesce, e lo dice: se un file non passa,
    il corpus e la stanza non partono, perché la stanza citerebbe un byte che
    di là non c'è. Rilanciarlo riparte dalla differenza.
    """
    t0 = clock()
    report: Dict[str, Any] = {
        "room_id": room_id, "peer_reached": False, "why": "",
        "plan_before": {}, "sent": [], "already_there": [], "failed": [],
        "bytes_sent": 0, "corpus": {}, "room": {}, "plan_after": {},
        "nowhere": [], "seconds": {}, "done": False}

    rows = source.inventory()
    theirs, why = transport.ask([r["ref"] for r in rows])
    report["seconds"]["plan_before"] = round(clock() - t0, 3)
    if why:
        report["why"] = why
        return report
    report["peer_reached"] = True
    four = reconcile.compare(rows, theirs)
    report["plan_before"] = {k: len(v) for k, v in four.items()}
    report["plan_before"]["bytes_to_send"] = reconcile.bytes_to_move(rows, four["to_send"])
    report["nowhere"] = list(four["nowhere"])

    # ── 1 · i byte, dal più leggero ──────────────────────────────────────────
    # Dal più piccolo al più grande, e non per estetica: è la politica 5
    # («prima il leggero») senza nessun caso speciale nel trasporto. Un
    # derivato leggero che il campo ha prodotto è un asset più piccolo, e
    # quindi arriva per primo.
    sizes = {r["ref"]: int(r.get("size") or 0) for r in rows}
    media = {r["ref"]: str(r.get("media_type") or "") for r in rows}
    t1 = clock()
    for ref in sorted(four["to_send"], key=lambda r: (sizes.get(r, 0), r)):
        data = source.read(ref)
        if data is None:
            report["failed"].append({"ref": ref, "why": "no longer readable here"})
            continue
        answer, why = transport.send_bytes(room_id=room_id, ref=ref, size=len(data),
                                           media_type=media.get(ref, ""), data=data)
        if why:
            report["failed"].append({"ref": ref, "why": why})
            continue
        if (answer or {}).get("stored"):
            report["sent"].append(ref)
            report["bytes_sent"] += len(data)
        else:
            report["already_there"].append(ref)
    report["seconds"]["bytes"] = round(clock() - t1, 3)
    if report["failed"]:
        report["why"] = (f"{len(report['failed'])} file(s) did not reach the peer: the "
                         "corpus and the room were NOT sent, because the room would cite "
                         "bytes that are not there. Run it again: it resumes from the "
                         "difference.")
        return _after(report, source, transport, rows, clock, t0)

    # ── 2 · la sezione di corpus: diritti e provenienza ──────────────────────
    t2 = clock()
    held_here = [r["ref"] for r in rows if r.get("here")]
    section = source.corpus_slice(held_here) if held_here else None
    if section and section.get("nodes"):
        answer, why = transport.send_corpus(section)
        if why:
            report["why"] = f"the corpus section was refused: {why}"
            report["seconds"]["corpus"] = round(clock() - t2, 3)
            return _after(report, source, transport, rows, clock, t0)
        report["corpus"] = {"nodes": len(section.get("nodes") or []),
                            "report": (answer or {}).get("report") or {}}
    else:
        report["corpus"] = {"nodes": 0}
    report["seconds"]["corpus"] = round(clock() - t2, 3)

    # ── 3 · la stanza: il grafo che cita i digest ────────────────────────────
    t3 = clock()
    record = source.room_record()
    record["absent"] = list(four["nowhere"])
    answer, why = transport.send_room(record)
    report["seconds"]["room"] = round(clock() - t3, 3)
    if why:
        report["why"] = f"the room was refused: {why}"
        return _after(report, source, transport, rows, clock, t0)
    report["room"] = answer or {}
    report["done"] = True
    return _after(report, source, transport, rows, clock, t0)


def _after(report: Dict[str, Any], source: Any, transport: Any,
           rows: List[Dict[str, Any]], clock: Callable[[], float],
           t0: float) -> Dict[str, Any]:
    """Il piano dopo: si richiede, non si deduce da quello che si è mandato."""
    theirs, why = transport.ask([r["ref"] for r in rows])
    if why:
        report["plan_after"] = {"why": why}
    else:
        four = reconcile.compare(rows, theirs)
        report["plan_after"] = {k: len(v) for k, v in four.items()}
        report["plan_after"]["to_send_refs"] = list(four["to_send"])
    report["seconds"]["total"] = round(clock() - t0, 3)
    return report


# ══════════════════════════════════════════════════════════════════════════════
# LA POLITICA — l'automatismo, e il suo interruttore
# ══════════════════════════════════════════════════════════════════════════════

_MEMORY: Dict[str, Any] = {}


def _path() -> Optional[pathlib.Path]:
    from . import transfer
    root = transfer._root()
    return (root / "sync-auto.json") if root is not None else None


def auto_policy() -> Dict[str, Any]:
    """`{enabled, peer, rooms, every}`. Spento finché un operatore non lo accende.

    Spento per difetto, e non per prudenza generica: «automatico» vuol dire
    spedire i dati di una stanza a un altro nodo senza che nessuno prema un
    bottone, e la prima volta lo deve decidere qualcuno, nominando il pari e
    le stanze."""
    path = _path()
    raw: Dict[str, Any] = dict(_MEMORY)
    if path is not None and path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = {}
    return {"enabled": bool(raw.get("enabled")), "peer": str(raw.get("peer") or ""),
            "rooms": [str(r) for r in raw.get("rooms") or [] if str(r)],
            "every": int(raw.get("every") or AUTO_EVERY),
            "set_by": raw.get("set_by"), "set_at": str(raw.get("set_at") or "")}


def set_auto_policy(*, enabled: bool, peer: str, rooms: List[str], every: int,
                    by: Optional[str], at: str) -> Dict[str, Any]:
    policy = {"enabled": bool(enabled), "peer": str(peer or ""),
              "rooms": sorted({str(r).strip() for r in rooms or [] if str(r).strip()}),
              "every": max(30, int(every or AUTO_EVERY)), "set_by": by, "set_at": at}
    path = _path()
    if path is None:
        _MEMORY.clear()
        _MEMORY.update(policy)
    else:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(policy, ensure_ascii=False, indent=1, sort_keys=True),
                       encoding="utf-8")
        tmp.replace(path)
    return auto_policy()
