"""La forma della stanza: il documento si converte quando la stanza lo apre
(MICRO allineamento alla dev253, decisione di E.D. del 29 dicembre 2026, sera).

## Il guasto che questo modulo impedisce

s3Dgraphy dev253 (MICRO-PYA8) toglie da `node.data` quarantaquattro chiavi che
dicono qualcosa del mondo — l'autore, la data, la licenza, lo strumento, la
nota — e ne fa nodi, archi o campi dichiarati. La libreria converte quando
APRE un file (`load_emjson_file`, `load_container`, `load_container_file`) e
non converte quando legge un documento già in memoria (`api.load_emjson`), che
è quello che il server fa in ogni punto.

Misurato il 29 dicembre 2026, sera, con la dev253 sulla sezione di una stanza e
`em.apply_op`, come fa la stanza:

* documento in forma vecchia (`D.1` con `data.author` «A. Maiuri») e una pagina
  che scrive la forma nuova (un nodo autore «B. Bianchi» e `has_author`): una
  pagina che legge `data.author` vede Maiuri, una che legge `author_name` vede
  Bianchi. Nessun avviso;
* documento già in forma nuova (`has_author` → Maiuri) e una pagina vecchia che
  scrive `data.author` «C. Verdi»: la vecchia legge Verdi, la nuova Maiuri. Lo
  dice solo l'avviso dei dati non dichiarati, a chi rilegge il documento.

Due forme nella stessa stanza, e due persone che credono di leggere la stessa
scheda. La scelta di E.D.: **la stanza converte il documento quando lo apre**,
una volta, con `s3dgraphy.data_to_nodes.migrate`; da lì dentro la forma è una.

## Come, e perché per operazioni

La stanza non riscrive il documento a mano: lo converte con le operazioni di
sempre (`add_node`, `add_edge`, `update_field` con `remove`), che `em.apply_op`
applica, il registro tiene e il replay restituisce. Un client che torna con la
sua copia vecchia e un `since` riceve la conversione come riceve il lavoro degli
altri, e le due copie restano una. Riscrivere la sezione con un giro intero
`load → migrate → dump` avrebbe buttato via gli orologi dei campi e le lapidi
del CRDT, e avrebbe dato ai client un documento cambiato sotto i piedi.

Le operazioni sono la differenza fra due letture dello STESSO documento: com'è
(`api.load_emjson`, che non converte) e dopo `migrate`. Tutte e due passano per
`graph_to_emjson`, quindi quello che il giro aggiunge o normalizza da sé (il
nodo `geo_position`, l'etichetta di una US) c'è nelle due e non diventa
un'operazione: resta solo lo spostamento.

## Una passata sola, e il verdetto

Nello stesso momento la stanza calcola il verdetto della validazione
(`api.validate`, con le contraddizioni nel tempo in `records`, s3Dgraphy
dev252): il documento si legge una volta e non due. Il verdetto non ferma
niente, mai: un documento contraddittorio entra e si lavora lo stesso.

Si calcola quando il documento entra in una stanza (la prima apertura della
copia di lavoro che non ha ancora un verdetto) e quando la stanza lo converte;
**non** a ogni apertura, perché su un nodo di classe A costa. Tutte e due le
cose si scrivono nell'intestazione del documento, `header.room_form`, e così:

* chi apre la stanza lo legge nell'istantanea e in `host_info.room_form`;
* chi scarica il file vede che una stanza l'ha convertito, con quale versione
  della libreria e quando: la stanza ha riscritto il documento di qualcuno, e
  lo dice invece di farlo di nascosto.

Il verdetto è quello del documento **com'era quando è entrato** (o quando è
stato convertito), con la data e la versione della libreria accanto: chi lavora
dopo può chiedere `POST /v1/validate` quando vuole il verdetto di adesso.

## Quando non c'è niente da fare

Il controllo che decide se serve la passata non legge il grafo: scorre i nodi
della sezione e chiede alla libreria, per tipo, quali chiavi `migrate` sposta
(`data_to_nodes.moves_of`). Su un documento già convertito e con il verdetto è
tutto il costo dell'apertura. Su una libreria senza `data_to_nodes` (un pin di
prima della dev253) non converte niente e lo dice.
"""

from __future__ import annotations

import copy
import logging
import time
import warnings
from typing import Any, Dict, Iterable, List, Optional, Tuple

log = logging.getLogger("stratigraph.room_form")

#: la chiave dell'intestazione dove la stanza scrive che cosa ha fatto
HEADER_KEY = "room_form"
#: quante conversioni si ricordano nell'intestazione: le ultime
CONVERSIONS_KEPT = 10
#: quanti record del verdetto viaggiano, per grafo: gli altri si contano
RECORDS_KEPT = 50


def library_version() -> str:
    try:
        import s3dgraphy
        return str(getattr(s3dgraphy, "__version__", "") or "?")
    except Exception:                                       # noqa: BLE001
        return "?"


def _d2n():
    """`s3dgraphy.data_to_nodes`, o None su una libreria di prima della dev253."""
    try:
        from s3dgraphy import data_to_nodes
    except Exception:                                       # noqa: BLE001
        return None
    if not hasattr(data_to_nodes, "migrate") or not hasattr(data_to_nodes, "moves_of"):
        return None
    return data_to_nodes


def _live(section: Dict[str, Any]) -> List[Dict[str, Any]]:
    """I nodi vivi di una sezione (senza le lapidi del CRDT), dalla libreria."""
    from s3dgraphy import api as em
    return [n for n in em.live_nodes(section) or [] if isinstance(n, dict)]


def _empty(value: Any) -> bool:
    return value is None or value == "" or value == [] or value == {}


def old_keys(section: Dict[str, Any], *, _cache: Optional[Dict[str, set]] = None
             ) -> List[Tuple[str, str, str]]:
    """Le chiavi in forma vecchia di una sezione: `(id del nodo, tipo, chiave)`.

    Non legge il grafo: chiede alla libreria, una volta per tipo, quali chiavi
    `migrate` sposta. È il controllo di ogni apertura, e il suo costo è quello
    di scorrere i nodi."""
    d2n = _d2n()
    if d2n is None:
        return []
    cache = _cache if _cache is not None else {}
    out: List[Tuple[str, str, str]] = []
    for node in _live(section):
        kind = node.get("node_type")
        if not isinstance(kind, str):
            continue
        if kind not in cache:
            try:
                cache[kind] = set(d2n.moves_of(kind))
            except Exception:                               # noqa: BLE001
                cache[kind] = set()
        keys = cache[kind]
        if not keys:
            continue
        for store in (node.get("data"), node.get("attributes")):
            if not isinstance(store, dict):
                continue
            for key in keys:
                if key in store and not _empty(store[key]):
                    out.append((str(node.get("id")), kind, key))
    return out


def needs_pass(document: Dict[str, Any]) -> bool:
    """Se aprire questo documento chiede la passata: chiavi vecchie in qualche
    grafo, o un documento che non ha ancora il suo verdetto."""
    form = (document.get("header") or {}).get(HEADER_KEY)
    if not isinstance(form, dict) or not isinstance(form.get("verdict"), dict):
        # una stanza vuota (le sezioni nate con lei, senza nodi) non ha niente
        # da giudicare: niente passata, niente scritto al suo posto
        return any(_live(section) for _gid, section in _sections(document))
    cache: Dict[str, set] = {}
    return any(old_keys(section, _cache=cache) for _gid, section in _sections(document))


def _sections(document: Dict[str, Any]) -> List[Tuple[str, Dict[str, Any]]]:
    return [(str(gid), section) for gid, section in (document.get("graphs") or {}).items()
            if isinstance(section, dict)]


# ── la differenza, in operazioni ─────────────────────────────────────────────

def _by_id(items: Iterable[Any]) -> Dict[str, Dict[str, Any]]:
    return {str(i.get("id")): i for i in items or [] if isinstance(i, dict) and i.get("id")}


def _ops_between(before: Dict[str, Any], after: Dict[str, Any], *,
                 language: Optional[str]) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Le operazioni che portano `before` ad `after` (due `graph_to_emjson` dello
    stesso grafo, prima e dopo `migrate`), e quello che un'operazione non sa dire.

    Mai una rimozione di un nodo o di un arco: `migrate` non ne fa, e se il
    confronto ne trovasse una sarebbe un difetto da dire, non un lavoro da fare."""
    from s3dgraphy.crdt import ops_for_local_change
    ops: List[Dict[str, Any]] = []
    unsaid: List[str] = []
    old_nodes, new_nodes = _by_id(before.get("nodes")), _by_id(after.get("nodes"))
    for node_id, node in new_nodes.items():
        was = old_nodes.get(node_id)
        if was is None:
            ops.extend(ops_for_local_change({"op": "add_node", "node": copy.deepcopy(node)},
                                            study_language=language))
            continue
        for field in ("name", "description"):
            if was.get(field) != node.get(field):
                if node.get(field) is None:
                    ops.append({"op": "update_field", "node_id": node_id,
                                "field": field, "remove": True})
                else:
                    ops.append({"op": "update_field", "node_id": node_id,
                                "field": field, "value": node.get(field)})
        old_data = was.get("data") if isinstance(was.get("data"), dict) else {}
        new_data = node.get("data") if isinstance(node.get("data"), dict) else {}
        for key in sorted(set(old_data) | set(new_data)):
            if key not in new_data:
                ops.append({"op": "update_field", "node_id": node_id,
                            "field": f"data.{key}", "remove": True})
            elif old_data.get(key) != new_data[key]:
                ops.append({"op": "update_field", "node_id": node_id,
                            "field": f"data.{key}", "value": copy.deepcopy(new_data[key])})
        for key in sorted((set(was) | set(node)) - {"id", "name", "description", "data"}):
            if was.get(key) != node.get(key):
                unsaid.append(f"{node_id}.{key}")
    for node_id in old_nodes.keys() - new_nodes.keys():
        unsaid.append(f"{node_id} (node gone)")
    old_edges, new_edges = _by_id(before.get("edges")), _by_id(after.get("edges"))
    for edge_id, edge in new_edges.items():
        was = old_edges.get(edge_id)
        if was is not None and was.get("attributes") == edge.get("attributes"):
            continue
        ops.extend(ops_for_local_change({"op": "add_edge", "edge": copy.deepcopy(edge)},
                                        study_language=language))
    for edge_id in old_edges.keys() - new_edges.keys():
        unsaid.append(f"{edge_id} (edge gone)")
    return ops, unsaid


# ── il verdetto ──────────────────────────────────────────────────────────────

def _verdict_of(report: Dict[str, Any]) -> Dict[str, Any]:
    """Il verdetto di un grafo come viaggia: i numeri, e i record del tempo con
    il loro codice e le loro frasi (i primi `RECORDS_KEPT`)."""
    records = [r for r in report.get("records") or [] if isinstance(r, dict)]
    kept = [{k: r.get(k) for k in ("code", "level", "nodes", "message", "message_en")
             if r.get(k) is not None} for r in records[:RECORDS_KEPT]]
    return {"ok": bool(report.get("ok")),
            "issues": len(report.get("issues") or []),
            "warnings": len(report.get("warnings") or []),
            "records": kept,
            "records_total": len(records),
            "issues_text": list(report.get("issues") or [])[:RECORDS_KEPT]}


# ── la passata ───────────────────────────────────────────────────────────────

def one_pass(document: Dict[str, Any], *, at: str) -> Dict[str, Any]:
    """Legge ogni grafo del documento UNA volta: lo converte se ha chiavi
    vecchie, e ne calcola il verdetto se il documento non l'ha ancora o se l'ha
    appena convertito. Non tocca `document`.

    → `{ops: {grafo: [operazioni]}, conversion: {...} | None, verdict: {...} |
    None, unsaid: [...], ms}`: `conversion` e `verdict` sono le voci da
    scrivere in `header.room_form`."""
    with warnings.catch_warnings():
        # la libreria avvisa dei dati non dichiarati a ogni scrittura: qui sono
        # proprio quelli che la passata sposta, e il suo referto li conta
        warnings.simplefilter("ignore")
        return _one_pass(document, at=at)


def _one_pass(document: Dict[str, Any], *, at: str) -> Dict[str, Any]:
    from s3dgraphy import api as em
    started = time.perf_counter()
    d2n = _d2n()
    header = document.get("header") or {}
    form = header.get(HEADER_KEY) if isinstance(header.get(HEADER_KEY), dict) else {}
    has_verdict = isinstance(form.get("verdict"), dict)
    language = header.get("language") if isinstance(header.get("language"), str) else None
    cache: Dict[str, set] = {}
    ops: Dict[str, List[Dict[str, Any]]] = {}
    moved: Dict[str, Dict[str, Any]] = {}
    verdicts: Dict[str, Dict[str, Any]] = {}
    unsaid: List[str] = []
    for gid, section in _sections(document):
        old = old_keys(section, _cache=cache) if d2n is not None else []
        if not old and has_verdict:
            continue
        graph, _warnings = em.load_emjson({"header": copy.deepcopy(header),
                                           "graph": copy.deepcopy(section)})
        if old:
            before = em.graph_to_emjson(graph)["graph"]
            result = d2n.migrate(graph)
            after = em.graph_to_emjson(graph)["graph"]
            these, missing = _ops_between(before, after, language=language)
            if these:
                ops[gid] = these
            unsaid.extend(f"{gid}:{m}" for m in missing)
            moved[gid] = {"moved": sum((result.get("moved") or {}).values()),
                          "keys": sorted({f"{t}.{k}" for t, k in (result.get("moved") or {})}),
                          "noted": len(result.get("noted") or []),
                          "operations": len(these)}
        if old or not has_verdict:
            try:
                verdicts[gid] = _verdict_of(em.validate(graph))
            except Exception as exc:                        # noqa: BLE001
                verdicts[gid] = {"ok": None, "error": f"{type(exc).__name__}: {exc}"}
    library = library_version()
    conversion = ({"what": "data_to_nodes", "library": f"s3dgraphy {library}",
                   "at": at, "graphs": moved} if moved else None)
    verdict = None
    if verdicts:
        merged = dict(form.get("verdict", {}).get("graphs") or {}) if has_verdict else {}
        merged.update(verdicts)
        verdict = {"library": f"s3dgraphy {library}", "at": at,
                   "ok": all(v.get("ok") is not False for v in merged.values()),
                   "graphs": merged}
    return {"ops": ops, "conversion": conversion, "verdict": verdict,
            "unsaid": unsaid, "ms": round((time.perf_counter() - started) * 1000, 1)}


def write_header(document: Dict[str, Any], outcome: Dict[str, Any]) -> bool:
    """Scrive nell'intestazione quello che la passata ha fatto. True se ha scritto."""
    if not outcome.get("conversion") and not outcome.get("verdict"):
        return False
    header = document.setdefault("header", {})
    form = header.get(HEADER_KEY) if isinstance(header.get(HEADER_KEY), dict) else {}
    form = dict(form)
    if outcome.get("conversion"):
        conversions = [c for c in form.get("conversions") or [] if isinstance(c, dict)]
        conversions.append(outcome["conversion"])
        form["conversions"] = conversions[-CONVERSIONS_KEPT:]
    if outcome.get("verdict"):
        form["verdict"] = outcome["verdict"]
    header[HEADER_KEY] = form
    return True


def said(document: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Quello che una stanza dice alla porta (`host_info.room_form`): l'ultima
    conversione e il verdetto, senza i testi lunghi. None se non c'è niente."""
    form = (document.get("header") or {}).get(HEADER_KEY)
    if not isinstance(form, dict):
        return None
    conversions = [c for c in form.get("conversions") or [] if isinstance(c, dict)]
    verdict = form.get("verdict") if isinstance(form.get("verdict"), dict) else None
    out: Dict[str, Any] = {"converted": bool(conversions)}
    if conversions:
        last = conversions[-1]
        out["last_conversion"] = {k: last.get(k) for k in ("what", "library", "at")}
        out["conversions"] = len(conversions)
    if verdict:
        graphs = verdict.get("graphs") or {}
        out["verdict"] = {
            "library": verdict.get("library"), "at": verdict.get("at"),
            "ok": verdict.get("ok"),
            "issues": sum(int(g.get("issues") or 0) for g in graphs.values()),
            "time_records": sum(int(g.get("records_total") or 0) for g in graphs.values()),
            "graphs_not_ok": sorted(gid for gid, g in graphs.items() if g.get("ok") is False)}
    return out
