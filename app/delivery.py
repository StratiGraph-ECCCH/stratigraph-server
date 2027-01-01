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

## I TIMBRI VIAGGIANO NELLA CORSIA DEL CORPUS, E PRIMA DEI BYTE

MICRO-DTC5 (E.D., 25 dicembre 2026). Dal MICRO-DTC1 il timbro non è più un
oggetto del bucket: sta nell'indice (`app/stamp_index.py`), quindi la corsia
dei byte non lo porta più. Lo porta la corsia del corpus, `POST /v1/sync/corpus`,
in una sezione a sé accanto al registro (`stamps`): i byte in base64, il
digest, lo sha256 dei byte, `covers`, i depositi. **Mai fusi**: chi riceve li
passa a `stamp_index.dissolve`, un deposito alla volta, con `via: sync:<nodo>`
e chi li aveva depositati in origine. Accanto viaggia la storia delle parole
(`words`), voce per voce.

Partono **prima dei byte**, in una busta della stessa porta senza registro:
un timbro senza ancora il suo oggetto si accoglie e aspetta (un timbro non è
un'affermazione che un byte ci sia, è il verbale di un byte), mentre un
registro che cita byte assenti sarebbe l'ordine sbagliato. Il registro resta
dopo i byte, come prima.

**Solo quelli che servono**: la stessa domanda dei file (`POST /v1/sync/ask`)
porta anche le coppie (digest, sha256 del timbro) e i digest di cui si vuole la
storia; il pari risponde quali tiene e con quali depositi. Si manda un timbro
che manca, o che di là c'è ma senza un deposito che qui c'è. Rifare la
consegna non aggiunge niente.

**Un pari più vecchio** non conosce la sezione: la sua risposta alla domanda
non porta la chiave `stamps`. Allora i timbri restano a casa, la consegna dei
file, del registro e della stanza va avanti, e il resoconto dice quanti sono
rimasti (`stamps.left_home`). Nel verso opposto, un pari vecchio manda il
timbro come oggetto e il legame `data.dtc_stamp` nel registro: chi riceve lo
prende dal bucket come fa la migrazione (`stamp_index.dissolve_links`).

## SOLO IL GRAFO, CON POCA LINEA (la politica 4, E.D., 25 dic 2026)

`drive(..., mode="graph")` manda i timbri, il corpus e la stanza, e **nessun
byte**. I file che il pari non ha non sono taciuti né dichiarati assenti:
partono come **riferimenti in viaggio** (`in_transit` nella busta della
stanza), ognuno con la CASA che ha qui (`asset_homes`: la stanza da cui i byte
sono entrati in questo nodo) e il nome di questo nodo, che il ricevente legge
dalla firma e non dal corpo. La porta li accetta senza 409 e li conta; chi
guarda la stanza di là sa dove sono i byte adesso, e nessuno inventa un
indirizzo (un nome di nodo e una stanza, non una URL).

**Si chiudono da soli.** Il ricevente segna «in viaggio» accanto alla casa del
file (`asset_homes`, il segno `away`) e lo toglie quando i byte arrivano, per
qualunque strada: la porta dei byte lo cancella, e comunque «in viaggio» vale
solo finché lo store non ha il digest. Non c'è un registro dei trasferimenti:
il giro pieno successivo richiede la differenza come sempre, e i file in
viaggio sono proprio quella differenza. Nel piano la lista si chiama
`in_transit` e si conta **accanto** alle quattro famiglie, che restano una
partizione: un file in viaggio è ancora `to_send` per chi lo deve mandare, e
`plan_after.to_send` non scende a zero per una consegna che i byte non li ha
portati.

## LA FINESTRA, CON L'ORA DEL CAMPO (la politica 3, E.D., 25 dic 2026)

`window: {"from": "22:00", "to": "06:00", "tz": "Europe/Rome", "outside":
"graph"}` accanto alle stanze in `sync-auto.json`. Conta la linea del cantiere,
quindi il fuso è **quello del campo e si dichiara**: senza `tz` (o con un fuso
che non esiste) la finestra non si accende, la porta lo dice in una frase, e
il giro fa quello che faceva senza finestra — non indovina l'ora del server.
Una finestra che scavalca la mezzanotte è il caso normale (`from` dopo `to`).
Fuori finestra: `outside: "nothing"` (il difetto: è che cos'è una finestra)
oppure `"graph"`, cioè la politica 4 — «di giorno solo il grafo, di notte
tutto». `next_rounds` dice quando cade il prossimo giro e il primo dentro la
finestra, perché un operatore deve vedere che cosa succederà senza aspettare.

**Prima il leggero (la politica 5): no, per ora** (E.D., 25 dic). Il nodo non
crea derivati dentro una stanza; resta l'ordine dal file più piccolo al più
grande, che non è un gancio ma un `sorted`. Non c'è niente da spegnere.

## IL RITIRO: IL CAMPO CHIAMA, E NELLA STESSA CHIAMATA SI PORTA A CASA

E.D., 27 dicembre 2026 (MICRO «il biglietto e il ritiro»). Le quattro porte di
sopra sono di spinta: chi ha i dati chiama. In cantiere il campo non ha
indirizzo né nome risolvibile, quindi l'istituzionale non lo può chiamare, e
la famiglia `to_ask` («ce l'ha lui e non io») restava da guardare. Adesso
`drive(..., sink=…)` ha un secondo tempo: **dopo aver spinto, ritira** (`pull`),
dalla porta `POST /v1/sync/pull` dell'altro, nello stesso ordine — timbri, byte,
corpus, stanza — e con le stesse regole: un byte che non arriva ferma il corpus
e la stanza; la differenza si ricalcola a ogni giro, quindi rilanciare riparte
da quello che manca e non raddoppia niente.

**Chi può avere che cosa lo decide l'istituzionale**: la porta di là risponde
solo per le stanze del biglietto di quel campo, e per ogni file dice se è
`open` (lo si può prendere) o `withheld` con la ragione; il campo non insiste.
Il resoconto del ritiro è un capitolo a sé (`report["pull"]`): quanti file presi,
quanti byte, quanto tempo — e **un ritiro che fallisce non tocca l'esito della
spinta** (`done` resta quello della spinta).

Le risposte del ritiro sono buste firmate (`PULLED`), aperte con la chiave
fidata sotto il nome del pari CHIAMATO (`transfer.opened_from`): portano il
grafo e i diritti che il campo scriverà, e la radice TLS protegge il canale ma
non dice chi ha scritto il contenuto. I byte no: si verificano col digest.

## LA CORSIA DEGLI ACCESSI: PARTE PER PRIMA

E.D., 1 gennaio 2027 («son delle cose che francamente potrebbero viaggiare con
una certa priorità»). Fino a quel giorno le persone di una stanza viaggiavano
soltanto dentro la busta della stanza, l'ultimo gradino: misurato, un byte che
non passava fermava anche l'accesso (la stanza non parte), e la porta della
stanza rifiuta con 409 se qualcuno è dentro. Su una campagna con otto giga di
fotogrammetria, un ruolo tolto la mattina arrivava dopo ore.

Adesso gli accessi hanno una porta loro, `POST /v1/sync/access` (la parola
`ACCESS`): soltanto l'elenco delle persone di una o più stanze — proprietario,
membri col ruolo, tolti — e niente altro. Il guidatore la manda **all'inizio
di ogni giro, prima della domanda sui byte**, in ogni modo compreso «solo il
grafo», e il giro automatico la manda anche fuori dalla finestra, quando il
resto non parte: un cambio d'accesso è minuscolo e riguarda la sicurezza, i
byte sono giganteschi e riguardano la comodità.

Tre vincoli, tenuti dalla porta: **non rifiuta se qualcuno è nella stanza**
(un ruolo tolto deve valere soprattutto mentre la persona lavora: ogni
scrittura rilegge il ruolo, `ws._role_now`, e la sessione di «Apri con
EMStudio» si rinnova solo con un ruolo, `ws._renew_session`); **non crea
stanze** (una stanza che di là non c'è si dice, `missing`, e la porta la
consegna vera); **una regola sola** — la stessa firma, la stessa lista di
fiducia, lo stesso `_twinning_door` e la stessa `_merge_people` della porta
della stanza, che continua a portare l'elenco anche lei: la fusione è
idempotente, e un pari più vecchio (404 sulla porta nuova) riceve le persone
come prima, con la stanza.

Nel ritiro è il passo `access` di `POST /v1/sync/pull`, il primo, prima del
piano; nel giro con `sink` le due metà degli accessi (spinta e ritiro) passano
prima di qualunque byte, in tutti e due i versi.

Un guasto della corsia **non ferma il resto**: la stanza porta comunque le
persone, e il giro dopo ci riprova. Senza registro, come tutto qui: l'elenco
si manda intero a ogni giro, e costa qualche centinaio di byte.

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

import datetime as _dt
import json
import pathlib
import time
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from . import reconcile

#: I file grandi (28 dic 2026): la domanda «dove sei arrivato con questo
#: digest?» e il pezzo che riparte da lì. Parole nuove e non `BYTES` con un
#: campo in più: un pari vecchio deve rifiutarle con una frase, non accettare
#: un pezzo come se fosse il file intero.
BYTES_AT = "stratigraph-sync-bytes-offset"
BYTES_PIECE = "stratigraph-sync-bytes-piece"

#: Da quanti byte un file è «grande» nel resoconto (`report["large"]`): quelli
#: che viaggiano in più di un pezzo, e di cui il pannello deve poter dire
#: quanto è arrivato e da dove è ripartito.
LARGE = 64 * 1024 * 1024

#: Le tre parole delle buste. Ognuna apre una porta sola: `transfer.opened`
#: controlla il formato contro quello che la PORTA si aspetta, mai contro
#: quello che la busta dice di essere.
BYTES = "stratigraph-sync-bytes"
CORPUS = "stratigraph-sync-corpus"
ROOM = "stratigraph-sync-room"

#: La corsia degli accessi (E.D., 1 gen 2027): le persone di una o più stanze,
#: e niente altro. Una parola sua, perché la porta non apra una stanza.
ACCESS = "stratigraph-sync-access"

#: Quante stanze in una busta della corsia. Un elenco di persone pesa poco;
#: il tetto è perché una busta sbagliata non diventi un lavoro senza fine.
ACCESS_ROOMS_MAX = 500

#: Il ritiro (E.D., 27 dic 2026): la domanda del campo e la risposta firmata
#: dell'istituzionale. Due parole, perché la risposta non apra la domanda.
PULL = "stratigraph-sync-pull"
PULLED = "stratigraph-sync-pulled"

#: Quanti timbri in una busta. I timbri veri pesano qualche kilobyte; cento
#: tengono una busta sotto il mezzo megabyte anche in base64, e una linea che
#: cade a metà perde una pagina, non tutto.
STAMPS_PER_ENVELOPE = 100

#: Dove viaggia la busta quando il corpo della richiesta sono i byte.
ENVELOPE_HEADER = "X-EM-Envelope"

#: Ogni quanto l'automatismo bussa, se nessuno dice altro. Cinque minuti: un
#: pari che torna raggiungibile riceve entro poco, e un pari che non risponde
#: costa un tentativo ogni cinque minuti, non un ciclo stretto.
AUTO_EVERY = 300

#: Le due consegne: tutto (byte, corpus, stanza) o solo il grafo (politica 4).
MODES = ("all", "graph")

#: Che cosa fa il giro fuori dalla finestra (politica 3).
OUTSIDE = ("nothing", "graph")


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
# I TIMBRI — la sezione accanto al registro (MICRO-DTC5)
# ══════════════════════════════════════════════════════════════════════════════

def stamp_record(entry: Dict[str, Any]) -> Dict[str, Any]:
    """Un timbro dell'indice come viaggia: i byte in base64, mai riscritti."""
    import base64
    return {"digest": f"sha256:{entry['digest']}",
            "stamp_sha256": entry["stamp_sha256"],
            "covers": entry.get("covers") or "artifact",
            "raw": base64.b64encode(bytes(entry["raw"])).decode("ascii"),
            # `origin_via` (MICRO-DTC7): the road the deposit FIRST came by,
            # passed on as it is — `None` when this node does not know it
            "deposits": [{"room": d.get("room") or "", "by": d.get("by") or "",
                          "at": d.get("at") or "", "via": d.get("via") or "",
                          "origin_via": d.get("origin_via") or None}
                         for d in entry.get("deposits") or []]}


def stamps_to_send(offered: List[Dict[str, Any]],
                   theirs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Dei timbri offerti, quelli che il pari non ha, o che ha senza un
    deposito che qui c'è. `theirs` è la risposta del pari (`stamp_index.held`)."""
    from . import stamp_index
    known = {(t.get("digest"), t.get("stamp_sha256")):
             {tuple(d) for d in t.get("deposits") or []} for t in theirs or []}
    out = []
    for entry in offered:
        key = (entry["digest"], entry["stamp_sha256"])
        if key not in known:
            out.append(entry)
            continue
        mine = {stamp_index.deposit_key(d) for d in entry.get("deposits") or []}
        if mine - known[key]:
            out.append(entry)
    return out


class StampsRefused(ValueError):
    """Una sezione di timbri che non dice il vero: niente entra."""


def receive_stamps(records: Any, words: Any, *, sender: str,
                   room: str = "") -> Dict[str, Any]:
    """La sezione dei timbri di una consegna, dentro l'indice di questo nodo.

    Prima si verifica TUTTO (i byte sono base64, il loro sha256 è quello
    dichiarato, il timbro parla del digest dichiarato), poi si scrive: una
    sezione con un timbro che non dice il vero non lascia niente, come i byte
    che non sono il digest della busta. Ogni deposito d'origine diventa un
    deposito qui (stessa stanza, stessa persona, stesso momento), con la strada
    `sync:<nodo>`. Un timbro senza depositi prende la stanza della busta.
    La strada d'origine (`origin_via`, MICRO-DTC7) si conserva com'è arrivata;
    un pari che non la manda (un nodo di prima) dà «non nota», mai inventata.
    → `{stamps, created, deposits_added, words_added}`.
    """
    import base64
    from . import stamp_index

    if records is None:
        records = []
    if not isinstance(records, list):
        raise StampsRefused("`stamps` is a list of stamps")
    via = f"sync:{sender or 'unknown'}"
    checked = []
    for i, rec in enumerate(records):
        if not isinstance(rec, dict):
            raise StampsRefused(f"stamp {i} is not an object")
        try:
            raw = base64.b64decode(str(rec.get("raw") or ""), validate=True)
        except Exception:      # noqa: BLE001
            raise StampsRefused(f"stamp {i}: `raw` is not base64") from None
        sha = stamp_index.sha256_of(raw)
        if sha != stamp_index.hex_of(rec.get("stamp_sha256")):
            raise StampsRefused(
                f"stamp {i}: its bytes are sha256 {sha} and the section says "
                f"{rec.get('stamp_sha256')!r} — nothing was filed")
        try:
            facts = stamp_index.read_facts(raw)
        except stamp_index.StampRefused as exc:
            raise StampsRefused(f"stamp {i}: {exc}") from None
        if facts["digest"] != stamp_index.hex_of(rec.get("digest")):
            raise StampsRefused(
                f"stamp {i} speaks for sha256:{facts['digest']} and the section files "
                f"it under {rec.get('digest')!r} — nothing was filed")
        deposits = [d for d in rec.get("deposits") or [] if isinstance(d, dict)]
        checked.append((raw, facts["digest"], deposits))

    out = {"stamps": len(checked), "created": 0, "deposits_added": 0, "words_added": 0}
    for raw, digest, deposits in checked:
        created = False
        for d in deposits or [{"room": room, "by": "", "at": None}]:
            got = stamp_index.dissolve(raw, room=str(d.get("room") or room or ""),
                                       who=str(d.get("by") or ""), via=via,
                                       expect=digest, at=(str(d.get("at") or "") or None),
                                       origin_via=(str(d.get("origin_via") or "") or None))
            created = created or bool(got["created"])
            out["deposits_added"] += int(bool(got["deposited"]))
        out["created"] += int(created)
    if isinstance(words, dict):
        for digest, entries in words.items():
            if isinstance(entries, list):
                out["words_added"] += stamp_index.accept_words(digest, entries, via=via)
    return out


def _send_stamps(source: Any, transport: Any, rows: List[Dict[str, Any]],
                 room_id: str, report: Dict[str, Any]) -> str:
    """Il gradino zero: i timbri e la storia delle parole, prima dei byte.

    Torna '' se si può andare avanti (anche quando il pari è vecchio: i timbri
    restano a casa e si dice), o il perché di un rifiuto."""
    offer = getattr(source, "stamps_for", None)
    ask = getattr(transport, "ask_stamps", None)
    send = getattr(transport, "send_stamps", None)
    out: Dict[str, Any] = {"offered": 0, "already_there": 0, "sent": 0,
                           "words_sent": 0, "left_home": 0, "words_left_home": 0}
    report["stamps"] = out
    if offer is None or ask is None or send is None:
        return ""
    refs = [r["ref"] for r in rows]
    offered = offer(refs) or []
    words_here = {}
    words_of = getattr(source, "words_for", None)
    if words_of is not None:
        words_here = words_of(refs) or {}
    out["offered"] = len(offered)
    if not offered and not words_here:
        return ""
    pairs = [[e["digest"], e["stamp_sha256"]] for e in offered]
    theirs, why = ask(pairs, sorted(words_here))
    if why:
        return f"the peer did not say which stamps it holds: {why}"
    if theirs is None:
        out["left_home"] = len(offered)
        out["words_left_home"] = sum(len(v) for v in words_here.values())
        out["why"] = ("the peer does not know the stamps section (an older node): "
                      f"{out['left_home']} stamp(s) stayed home; files, register and "
                      "room went on")
        return ""
    todo = stamps_to_send(offered, theirs.get("stamps") or [])
    out["already_there"] = len(offered) - len(todo)
    have = theirs.get("words") or {}
    words = {d: [e for e in entries if _word_key(e) not in set(have.get(d) or [])]
             for d, entries in words_here.items()}
    words = {d: v for d, v in words.items() if v}
    pages = [todo[i:i + STAMPS_PER_ENVELOPE]
             for i in range(0, len(todo), STAMPS_PER_ENVELOPE)] or [[]]
    for n, page in enumerate(pages):
        page_words = words if n == 0 else {}
        if not page and not page_words:
            continue
        answer, why = send([stamp_record(e) for e in page], page_words, room_id)
        if why:
            return (f"the stamps were refused after {out['sent']} of {len(todo)}: {why}. "
                    "Run it again: it asks again which ones the peer holds")
        out["sent"] += len(page)
        out["words_sent"] += sum(len(v) for v in page_words.values())
    return ""


def _word_key(entry: Dict[str, Any]) -> str:
    from . import stamp_index
    return stamp_index.word_key(entry)


# ══════════════════════════════════════════════════════════════════════════════
# IL GUIDATORE — chi manda
# ══════════════════════════════════════════════════════════════════════════════
#
# Prende due cose astratte, e per questo si prova senza due nodi accesi:
#
# * la FONTE: `inventory()`, `read(ref)`, `corpus_slice(refs)`, `room_record()`,
#   e se li sa dare `stamps_for(refs)` (le voci dell'indice) e `words_for(refs)`
#   — dentro il server sono gli store locali; nello script di prova sono le
#   rotte di un nodo raggiunto con un token;
# * il TRASPORTO: `ask(refs)`, `send_bytes(...)`, `send_corpus(section)`,
#   `send_room(record)` — ognuno torna `(risposta, perché_no)`; e, per i timbri,
#   `ask_stamps(pairs, digests)` → `({stamps, words} | None se il pari è
#   vecchio, perché_no)` e `send_stamps(records, words, room)`.

def _ask(transport: Any, refs: List[str]) -> Tuple[Dict[str, bool], List[str], str]:
    """La domanda al pari, con i riferimenti che il pari tiene «in viaggio»
    quando il trasporto li sa leggere (`ask_plan`). Un trasporto o un pari di
    prima: nessuno in viaggio, che è la verità di un nodo che non li conosce."""
    plan = getattr(transport, "ask_plan", None)
    if plan is not None:
        return plan(refs)
    theirs, why = transport.ask(refs)
    return theirs, [], why


def drive(source: Any, transport: Any, *, room_id: str, mode: str = "all",
          clock: Callable[[], float] = time.monotonic,
          sink: Any = None) -> Dict[str, Any]:
    """Una stanza consegnata a un pari, e poi — con `sink` — ritirata da lui.

    Si ferma al primo gradino che non riesce, e lo dice: se un file non passa,
    il corpus e la stanza non partono, perché la stanza citerebbe un byte che
    di là non c'è. Rilanciarlo riparte dalla differenza.

    `mode="graph"` (politica 4) salta i byte: i file che il pari non ha
    partono come riferimenti in viaggio, con la loro casa di qui.

    `sink` (il ritiro, 27 dic 2026): dopo la spinta, quello che il pari tiene
    per questo nodo arriva in `report["pull"]`, con il suo esito. `source`
    None: la stanza qui non c'è ancora, e c'è solo da prendere.
    """
    # ── la corsia degli accessi, prima di tutto (1 gen 2027) ─────────────────
    access = send_access(source, transport, room_id=room_id, clock=clock)
    taken = take_access(sink, transport, room_id=room_id, clock=clock) \
        if sink is not None else None
    report = _push(source, transport, room_id=room_id, mode=mode, clock=clock)
    if access is not None:
        report["access"] = access
    if sink is not None:
        if report.get("peer_reached") or source is None:
            report["pull"] = pull(sink, transport, room_id=room_id, mode=mode, clock=clock)
        else:
            report["pull"] = {"reached": False, "done": False,
                              "why": "not tried: the peer did not answer the push"}
        if taken is not None:
            report["pull"]["access"] = taken
    return report


def send_access(source: Any, transport: Any, *, room_id: str,
                clock: Callable[[], float] = time.monotonic) -> Optional[Dict[str, Any]]:
    """La corsia degli accessi, nel verso della spinta: l'elenco delle persone
    di questa stanza, al pari, prima dei byte. → il resoconto `access`, o None
    quando fonte o trasporto non la conoscono (una fonte di prima, uno script).

    `{sent, done, why, room: {taken, missing?, people?}, seconds}`. Un pari più
    vecchio (404) non è un guasto: `old_peer`, e le persone viaggiano con la
    stanza come prima."""
    record_of = getattr(source, "access_record", None)
    door = getattr(transport, "send_access", None)
    if source is None or record_of is None or door is None:
        return None
    t0 = clock()
    out: Dict[str, Any] = {"sent": False, "done": False, "why": "", "room": {}}
    try:
        acl = record_of()
    except Exception as exc:  # noqa: BLE001 — un elenco che non si legge non ferma il giro
        out["why"] = f"the access list here will not read: {exc}"
        out["seconds"] = round(clock() - t0, 3)
        return out
    answer, why = door([{"room": room_id, "acl": acl}])
    out["seconds"] = round(clock() - t0, 3)
    out["sent"] = True
    if why:
        out["why"] = why
        if _not_found(why):
            out["old_peer"] = ("the peer does not know the access lane (it is older than "
                               "1 Jan 2027): the people travel with the room, after the bytes")
        return out
    rows = [r for r in (answer or {}).get("rooms") or [] if isinstance(r, dict)]
    mine = next((r for r in rows if r.get("room") == room_id), {})
    out["room"] = mine
    out["done"] = bool(mine.get("taken"))
    if not out["done"]:
        out["why"] = str(mine.get("why") or "the peer did not say it took the list")
    return out


def take_access(sink: Any, transport: Any, *, room_id: str,
                clock: Callable[[], float] = time.monotonic) -> Optional[Dict[str, Any]]:
    """La corsia degli accessi, nel verso del ritiro: il passo `access` della
    porta `POST /v1/sync/pull`, prima del piano. Stesso resoconto di
    `send_access`, con `room` che dice che cosa è cambiato QUI."""
    taking = getattr(sink, "take_access", None)
    if taking is None or getattr(transport, "pull", None) is None:
        return None
    t0 = clock()
    out: Dict[str, Any] = {"sent": True, "done": False, "why": "", "room": {}}
    got, why = transport.pull("access", room_id)
    if why:
        out["why"] = why
        if "a pull step is one of" in why:
            out["old_peer"] = ("the peer does not give the access lane (it is older than "
                               "1 Jan 2027): the people come with the room, after the bytes")
        out["seconds"] = round(clock() - t0, 3)
        return out
    if got.get("missing"):
        out["room"] = {"taken": False, "missing": True,
                       "why": str(got.get("why") or "the room is not on the peer")}
        out["why"] = out["room"]["why"]
    else:
        out["room"] = taking(got.get("acl") or {}) or {}
        out["done"] = bool(out["room"].get("taken"))
        if not out["done"]:
            out["why"] = str(out["room"].get("why") or "")
    out["seconds"] = round(clock() - t0, 3)
    return out


def _not_found(why: str) -> bool:
    return "answered 404" in str(why)


def _push(source: Any, transport: Any, *, room_id: str, mode: str,
          clock: Callable[[], float]) -> Dict[str, Any]:
    if mode not in MODES:
        raise ValueError(f"mode is one of {', '.join(MODES)}, not {mode!r}")
    t0 = clock()
    report: Dict[str, Any] = {
        "room_id": room_id, "mode": mode, "peer_reached": False, "why": "",
        "plan_before": {}, "sent": [], "already_there": [], "failed": [],
        "bytes_sent": 0, "stamps": {}, "corpus": {}, "room": {}, "plan_after": {},
        "nowhere": [], "in_transit": [], "large": [], "seconds": {}, "done": False}
    if source is None:
        # the room is not on this node yet (it comes with the ticket): nothing
        # to send, and that is not a failure of the push
        report["done"] = True
        report["push_skipped"] = "the room is not on this node yet: nothing to send, only to take"
        report["seconds"]["total"] = 0.0
        return report

    rows = source.inventory()
    theirs, awaited, why = _ask(transport, [r["ref"] for r in rows])
    report["seconds"]["plan_before"] = round(clock() - t0, 3)
    if why:
        report["why"] = why
        return report
    report["peer_reached"] = True
    four = reconcile.compare(rows, theirs)
    report["plan_before"] = _counts(four, awaited)
    report["plan_before"]["bytes_to_send"] = reconcile.bytes_to_move(rows, four["to_send"])
    report["nowhere"] = list(four["nowhere"])

    # ── 0 · i timbri, prima dei byte (MICRO-DTC5) ────────────────────────────
    t0s = clock()
    why = _send_stamps(source, transport, rows, room_id, report)
    report["seconds"]["stamps"] = round(clock() - t0s, 3)
    if why:
        report["why"] = why
        return _after(report, source, transport, rows, clock, t0)

    # ── 1 · i byte, dal più leggero ──────────────────────────────────────────
    # Dal più piccolo al più grande, e non per estetica: è la politica 5
    # («prima il leggero») senza nessun caso speciale nel trasporto. Un
    # derivato leggero che il campo ha prodotto è un asset più piccolo, e
    # quindi arriva per primo.
    sizes = {r["ref"]: int(r.get("size") or 0) for r in rows}
    media = {r["ref"]: str(r.get("media_type") or "") for r in rows}
    t1 = clock()
    # Solo il grafo (politica 4): nessun byte parte, e quelli che mancano di
    # là viaggiano come riferimenti con la loro casa di qui.
    todo = [] if mode == "graph" else four["to_send"]
    for ref in sorted(todo, key=lambda r: (sizes.get(r, 0), r)):
        _send_one(source, transport, room_id, ref, sizes.get(ref, 0), media.get(ref, ""),
                  report, clock)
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
    if mode == "graph" and four["to_send"]:
        home_of = getattr(source, "home_of", None)
        record["in_transit"] = [
            {"ref": ref, "home": (home_of(ref) if home_of is not None else None) or room_id,
             "size": sizes.get(ref) or None, "media_type": media.get(ref) or ""}
            for ref in four["to_send"]]
        report["in_transit"] = list(four["to_send"])
    answer, why = transport.send_room(record)
    report["seconds"]["room"] = round(clock() - t3, 3)
    if why:
        report["why"] = f"the room was refused: {why}"
        if record.get("in_transit") and "bytes first" in str(why):
            report["why"] += (" — the peer does not take references in transit: it is "
                              "older than the graph-only delivery, and needs the full one")
        return _after(report, source, transport, rows, clock, t0)
    report["room"] = answer or {}
    report["done"] = True
    return _after(report, source, transport, rows, clock, t0)


def _send_one(source: Any, transport: Any, room_id: str, ref: str, size: int,
              media_type: str, report: Dict[str, Any], clock: Callable[[], float]) -> None:
    """Un file verso il pari, e la sua riga nel resoconto.

    **A flusso, quando fonte e trasporto lo sanno fare** (28 dic 2026): la
    fonte dà `read_range(ref, start, length)` e il trasporto `send_file(...,
    reader=…)`, che chiede al pari dove è arrivato e manda il resto a pezzi.
    Il file intero non è mai in memoria: il tetto del processo è un pezzo di
    lettura, qualunque sia la dimensione del file. Una fonte o un trasporto di
    prima (le prove, uno script) passano per `read` + `send_bytes`, come prima.

    I file grandi (`LARGE`) hanno una riga in `report["large"]`: quanto è
    arrivato, da dove è ripartito (`resumed_from`), se è finito e quanto ci ha
    messo — anche, e soprattutto, quando non è finito."""
    reader = getattr(source, "read_range", None)
    streaming = getattr(transport, "send_file", None)
    started = clock()
    if reader is not None and streaming is not None and size > 0:
        answer, why = streaming(room_id=room_id, ref=ref, size=size, media_type=media_type,
                                reader=lambda start, length: reader(ref, start, length))
        answer = answer or {}
        moved = int(answer.get("bytes_moved") or 0)
        report["bytes_sent"] += moved
        line = {"ref": ref, "size": size, "arrived": int(answer.get("arrived") or 0),
                "resumed_from": answer.get("resumed_from"), "done": not why,
                "resumable": answer.get("resumable", True),
                "seconds": round(clock() - started, 3)}
        if answer.get("note"):
            line["note"] = answer["note"]
            report["old_peer"] = answer["note"]
        if why:
            line["why"] = why
            report["failed"].append({"ref": ref, "why": why, "arrived": line["arrived"],
                                     "size": size, "resumed_from": line["resumed_from"]})
        elif answer.get("stored"):
            report["sent"].append(ref)
        else:
            report["already_there"].append(ref)
        if size >= LARGE:
            report.setdefault("large", []).append(line)
        return
    data = source.read(ref)
    if data is None:
        report["failed"].append({"ref": ref, "why": "no longer readable here"})
        return
    answer, why = transport.send_bytes(room_id=room_id, ref=ref, size=len(data),
                                       media_type=media_type, data=data)
    if why:
        report["failed"].append({"ref": ref, "why": why})
        return
    if (answer or {}).get("stored"):
        report["sent"].append(ref)
        report["bytes_sent"] += len(data)
    else:
        report["already_there"].append(ref)


def _after(report: Dict[str, Any], source: Any, transport: Any,
           rows: List[Dict[str, Any]], clock: Callable[[], float],
           t0: float) -> Dict[str, Any]:
    """Il piano dopo: si richiede, non si deduce da quello che si è mandato."""
    theirs, awaited, why = _ask(transport, [r["ref"] for r in rows])
    if why:
        report["plan_after"] = {"why": why}
    else:
        four = reconcile.compare(rows, theirs)
        report["plan_after"] = _counts(four, awaited)
        report["plan_after"]["to_send_refs"] = list(four["to_send"])
    report["seconds"]["total"] = round(clock() - t0, 3)
    return report


# ══════════════════════════════════════════════════════════════════════════════
# IL RITIRO — chi chiama si porta a casa (E.D., 27 dic 2026)
# ══════════════════════════════════════════════════════════════════════════════
#
# Il POZZO (`sink`) è questo nodo visto da chi ritira: `has(ref)`,
# `put(ref, data, media_type)`, `stamps_held(refs)` → `(coppie tenute, parole
# tenute)`, `take_stamps(records, words)`, `take_corpus(section)`,
# `take_room(record, excused, in_transit)` → `(resoconto, perché_no)`.
# Il TRASPORTO aggiunge `pull(step, room, **campi)` → `(risposta, perché_no)` e
# `pull_bytes(room, ref, size)` → `(byte | None, perché_no)`.
#
# I file grandi (28 dic 2026): un pozzo che dà anche `keeper(ref, size,
# media_type)` e un trasporto che dà `take_file(...)` ritirano a flusso, a
# pezzi e ripresi dal mezzo file (`_take_one`); gli altri come prima.

def pull(sink: Any, transport: Any, *, room_id: str, mode: str = "all",
         clock: Callable[[], float] = time.monotonic) -> Dict[str, Any]:
    """Quello che il pari tiene per questo nodo, portato a casa. Il resoconto.

    Timbri, byte (dal più leggero), corpus, stanza — l'ordine della spinta, e
    la stessa regola: un file che non arriva ferma il corpus e la stanza.
    `mode="graph"`: niente byte, e i file che mancano qui arrivano come
    riferimenti in viaggio con la casa di là. Nessun registro: rilanciato,
    chiede di nuovo il piano e prende solo la differenza."""
    t0 = clock()
    out: Dict[str, Any] = {
        "reached": False, "done": False, "why": "", "plan": {}, "taken": [],
        "bytes_taken": 0, "already_here": [], "failed": [], "withheld": [],
        "missing_there": [], "in_transit": [], "large": [], "stamps": {}, "corpus": {},
        "room": {}, "seconds": {}}
    if getattr(transport, "pull", None) is None:
        out["why"] = "this transport cannot take from the peer"
        return out

    def _end(why: str = "") -> Dict[str, Any]:
        out["why"] = why
        out["seconds"]["total"] = round(clock() - t0, 3)
        return out

    plan, why = transport.pull("plan", room_id)
    out["seconds"]["plan"] = round(clock() - t0, 3)
    if why:
        return _end(why)
    out["reached"] = True
    files = [f for f in plan.get("files") or [] if isinstance(f, dict) and f.get("ref")]
    open_ = [f for f in files if f.get("state") == "open"]
    out["withheld"] = [{"ref": f["ref"], "why": str(f.get("why") or "")}
                       for f in files if f.get("state") == "withheld"]
    out["missing_there"] = [f["ref"] for f in files if f.get("state") == "missing"]
    todo = [f for f in open_ if not sink.has(f["ref"])]
    out["already_here"] = [f["ref"] for f in open_ if sink.has(f["ref"])]
    out["plan"] = {"cited": len(files), "open": len(open_), "withheld": len(out["withheld"]),
                   "missing_there": len(out["missing_there"]), "to_take": len(todo),
                   "bytes_to_take": sum(int(f.get("size") or 0) for f in todo)}

    # ── 0 · i timbri ─────────────────────────────────────────────────────────
    t = clock()
    refs = [f["ref"] for f in open_]
    stamps = {"taken": 0, "words_taken": 0, "created": 0}
    out["stamps"] = stamps
    if refs:
        for _ in range(1000):            # a page at a time, until nothing is left
            held, words = sink.stamps_held(refs)
            got, why = transport.pull("stamps", room_id, refs=refs, held=held, words=words)
            if why:
                out["seconds"]["stamps"] = round(clock() - t, 3)
                return _end(f"the stamps were not taken: {why}")
            records, told = got.get("stamps") or [], got.get("words") or {}
            if not records and not told:
                break
            done = sink.take_stamps(records, told)
            stamps["taken"] += len(records)
            stamps["words_taken"] += sum(len(v) for v in told.values() if isinstance(v, list))
            stamps["created"] += int((done or {}).get("created") or 0)
            moved = sum(int((done or {}).get(k) or 0)
                        for k in ("created", "deposits_added", "words_added"))
            if not got.get("more") or not moved:
                break                    # nothing new came in: asking again would loop
    out["seconds"]["stamps"] = round(clock() - t, 3)

    # ── 1 · i byte, dal più leggero ──────────────────────────────────────────
    t = clock()
    if mode != "graph":
        for f in sorted(todo, key=lambda f: (int(f.get("size") or 0), f["ref"])):
            ref = f["ref"]
            if _take_one(sink, transport, room_id, f, out, clock):
                continue
            data, why = transport.pull_bytes(room_id, ref, int(f.get("size") or 0))
            if why or data is None:
                out["failed"].append({"ref": ref, "why": why or "no bytes came"})
                continue
            import hashlib
            if "sha256:" + hashlib.sha256(data).hexdigest() != ref:
                out["failed"].append({"ref": ref, "why": (
                    f"the {len(data)} bytes that came are not {ref}: not kept")})
                continue
            sink.put(ref, data, str(f.get("media_type") or ""))
            out["taken"].append(ref)
            out["bytes_taken"] += len(data)
    else:
        out["in_transit"] = [f["ref"] for f in todo]
    out["seconds"]["bytes"] = round(clock() - t, 3)
    if out["failed"]:
        return _end(f"{len(out['failed'])} file(s) did not come: the corpus and the room were "
                    "NOT taken, because the room would cite bytes that are not here. Run it "
                    "again: it resumes from the difference")

    # ── 2 · il corpus ────────────────────────────────────────────────────────
    t = clock()
    if refs:
        got, why = transport.pull("corpus", room_id, refs=refs)
        if why:
            out["seconds"]["corpus"] = round(clock() - t, 3)
            return _end(f"the corpus section was not taken: {why}")
        section = got.get("section")
        if isinstance(section, dict) and section.get("nodes"):
            out["corpus"] = {"nodes": len(section["nodes"]),
                             "report": sink.take_corpus(section) or {}}
        else:
            out["corpus"] = {"nodes": 0}
    else:
        out["corpus"] = {"nodes": 0}
    out["seconds"]["corpus"] = round(clock() - t, 3)

    # ── 3 · la stanza ────────────────────────────────────────────────────────
    t = clock()
    got, why = transport.pull("room", room_id)
    if why:
        out["seconds"]["room"] = round(clock() - t, 3)
        return _end(f"the room was not taken: {why}")
    record = got.get("record") or {}
    excused = [w["ref"] for w in out["withheld"]] + list(out["missing_there"])
    travelling = [{"ref": f["ref"], "home": f.get("home") or room_id,
                   "size": f.get("size") or None, "media_type": f.get("media_type") or ""}
                  for f in todo] if mode == "graph" else []
    room, why = sink.take_room(record, excused, travelling)
    out["seconds"]["room"] = round(clock() - t, 3)
    if why:
        return _end(f"the room that came was not written here: {why}")
    out["room"] = room or {}
    out["done"] = True
    return _end("")


def _take_one(sink: Any, transport: Any, room_id: str, f: Dict[str, Any],
              out: Dict[str, Any], clock: Callable[[], float]) -> bool:
    """Un file dal pari, e la sua riga nel resoconto del ritiro — lo specchio
    di `_send_one` (28 dic 2026, MICRO «il ritiro dei file grandi»).

    **A flusso, quando pozzo e trasporto lo sanno fare**: il pozzo dà
    `keeper(ref, size, media_type)` (un `uploads.PartialKeeper`, il mezzo file
    su questo disco) e il trasporto `take_file(..., keeper=…)`, che chiede al
    pari il resto a pezzi e lo scrive a fette. Il file intero non è mai in
    memoria, e un ritiro interrotto (la linea, o il computer spento) riparte
    dal mezzo file al giro dopo. False quando non lo sanno fare: allora il
    chiamante passa per `pull_bytes` + `put`, come prima.

    I file grandi (`LARGE`) hanno una riga in `out["large"]`, con le stesse
    parole dell'invio: `arrived`, `resumed_from`, `done`, `resumable`,
    `seconds`, e `why` quando non è finito."""
    keeper_of = getattr(sink, "keeper", None)
    taking = getattr(transport, "take_file", None)
    size = int(f.get("size") or 0)
    if keeper_of is None or taking is None or size <= 0:
        return False
    ref = f["ref"]
    media_type = str(f.get("media_type") or "")
    started = clock()
    answer, why = taking(room_id=room_id, ref=ref, size=size, media_type=media_type,
                         keeper=keeper_of(ref, size, media_type))
    answer = answer or {}
    out["bytes_taken"] += int(answer.get("bytes_moved") or 0)
    line = {"ref": ref, "size": size, "arrived": int(answer.get("arrived") or 0),
            "resumed_from": answer.get("resumed_from"), "done": not why,
            "resumable": answer.get("resumable", True),
            "seconds": round(clock() - started, 3)}
    if answer.get("note"):
        line["note"] = answer["note"]
        out["old_peer"] = answer["note"]
    if why:
        line["why"] = why
        out["failed"].append({"ref": ref, "why": why, "arrived": line["arrived"],
                              "size": size, "resumed_from": line["resumed_from"]})
    else:
        out["taken"].append(ref)
    if size >= LARGE:
        out.setdefault("large", []).append(line)
    return True


def in_transit(four: Dict[str, List[str]], awaited_there: Iterable[str],
               awaited_here: Iterable[str] = ()) -> List[str]:
    """La lista accanto alle quattro famiglie: i file citati che stanno
    viaggiando fra i due nodi — da mandare e attesi di là, o da chiedere e
    attesi qui. Non è una quinta famiglia: è un'annotazione delle prime due."""
    there = {str(r) for r in awaited_there or []}
    here = {str(r) for r in awaited_here or []}
    return sorted({r for r in four.get("to_send") or [] if r in there}
                  | {r for r in four.get("to_ask") or [] if r in here})


def _counts(four: Dict[str, List[str]], awaited: Iterable[str]) -> Dict[str, Any]:
    out: Dict[str, Any] = {k: len(v) for k, v in four.items()}
    out["in_transit"] = len(in_transit(four, awaited))
    return out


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
    window = raw.get("window")
    try:
        window = read_window(window) if window else None
    except ValueError as exc:
        # scritta a mano e scritta male: spenta, e si dice — mai indovinata
        window = {"from": "", "to": "", "tz": "", "outside": "nothing",
                  "on": False, "why": f"the window in sync-auto.json does not read: {exc}"}
    return {"enabled": bool(raw.get("enabled")), "peer": str(raw.get("peer") or ""),
            "rooms": [str(r) for r in raw.get("rooms") or [] if str(r)],
            "every": int(raw.get("every") or AUTO_EVERY), "window": window,
            "set_by": raw.get("set_by"), "set_at": str(raw.get("set_at") or "")}


def set_auto_policy(*, enabled: bool, peer: str, rooms: List[str], every: int,
                    by: Optional[str], at: str,
                    window: Optional[Dict[str, Any]] = None,
                    strict: bool = False) -> Dict[str, Any]:
    """Scrive la politica. `window` si valida prima (ValueError: niente scritto)
    e si conserva com'è stata detta, senza i campi calcolati. `strict`: la
    finestra è detta adesso, e senza un fuso che il nodo conosce si rifiuta
    (`read_window`); una finestra già scritta che si riporta non lo è."""
    told = None
    if window:
        w = read_window(window, strict=strict)
        told = {k: w[k] for k in ("from", "to", "tz", "outside")}
    policy = {"enabled": bool(enabled), "peer": str(peer or ""),
              "rooms": sorted({str(r).strip() for r in rooms or [] if str(r).strip()}),
              "every": max(30, int(every or AUTO_EVERY)), "window": told,
              "set_by": by, "set_at": at}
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


# ══════════════════════════════════════════════════════════════════════════════
# LA FINESTRA — con l'ora del campo (politica 3)
# ══════════════════════════════════════════════════════════════════════════════

def _minutes(text: Any, field: str) -> int:
    raw = str(text or "").strip()
    parts = raw.split(":")
    if len(parts) != 2 or not all(p.isdigit() and len(p) == 2 for p in parts):
        raise ValueError(f"`{field}` is an hour as HH:MM (24 hours), not {raw!r}")
    h, m = int(parts[0]), int(parts[1])
    if h > 23 or m > 59:
        raise ValueError(f"`{field}` is an hour as HH:MM (24 hours), not {raw!r}")
    return h * 60 + m


def read_window(raw: Any, *, strict: bool = False) -> Dict[str, Any]:
    """La finestra detta → `{from, to, tz, outside, on, why}`.

    ValueError per una finestra scritta male (ore che non sono ore, `from` uguale
    a `to`, un `outside` sconosciuto): quella non si scrive.

    **Il fuso** (E.D., 27 dic 2026, domanda 1). Con `strict` — chi SCRIVE una
    finestra adesso: la porta, il biglietto — un fuso mancante o sconosciuto è
    un ValueError come le ore sbagliate, e non si scrive niente: l'errore lo
    vede chi configura, non chi paga la bolletta tre giorni dopo, perché una
    finestra spenta lascia il giro mandare tutto. Senza `strict` — chi LEGGE ciò
    che è già scritto (il file di prima, una mano nel file) — la finestra resta
    SPENTA con la sua frase: una politica già scritta non si rompe in lettura, e
    spegnere il giro resta sempre possibile."""
    if not isinstance(raw, dict):
        raise ValueError("the window is an object: {\"from\": \"22:00\", \"to\": \"06:00\", "
                         "\"tz\": \"Europe/Rome\"}")
    start, end = _minutes(raw.get("from"), "from"), _minutes(raw.get("to"), "to")
    if start == end:
        raise ValueError("`from` and `to` are the same hour: a window of nothing, or of the "
                         "whole day — without a window the round always sends everything")
    outside = str(raw.get("outside") or "nothing").strip()
    if outside not in OUTSIDE:
        raise ValueError(f"`outside` is one of {', '.join(OUTSIDE)}, not {outside!r}")
    tz = str(raw.get("tz") or "").strip()
    out = {"from": f"{start // 60:02d}:{start % 60:02d}", "to": f"{end // 60:02d}:{end % 60:02d}",
           "tz": tz, "outside": outside, "on": False, "why": ""}
    if strict and not tz:
        raise ValueError(TZ_MISSING)
    if strict and _zone(tz) is None:
        raise ValueError(TZ_UNKNOWN.format(tz=tz))
    if not tz:
        out["why"] = ("the window has no `tz`, so it is OFF: the hours are the field's, and "
                      "this node does not guess them from the server's clock. Say the time zone "
                      "of the site (for example \"Europe/Rome\"); until then every round sends "
                      "everything, as without a window")
        return out
    if _zone(tz) is None:
        out["why"] = (f"the window's time zone {tz!r} is not one this node knows (an IANA name, "
                      "for example \"Europe/Rome\"), so the window is OFF: until it is said "
                      "right every round sends everything, as without a window")
        return out
    out["on"] = True
    return out


#: Le frasi del rifiuto (strict): le ore sono quelle del campo, il nodo non le
#: indovina dall'orologio del server, e come si scrive il fuso.
TZ_MISSING = ("the window has no `tz`: its hours are the FIELD's, and this node does not guess "
              "them from the server's clock. Say the time zone of the site, as an IANA name — "
              "\"tz\": \"Europe/Rome\" — and write the window again. Nothing was written: "
              "a window without its time zone would be off, and every round would send everything")
TZ_UNKNOWN = ("the window's time zone {tz!r} is not one this node knows: its hours are the "
              "FIELD's, and this node does not guess them from the server's clock. Write it as "
              "an IANA name — \"tz\": \"Europe/Rome\". Nothing was written")


def _zone(name: str):
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception:          # noqa: BLE001 — un nome che non c'è, o un sistema senza fusi
        return None


def _utc(now: Optional[_dt.datetime]) -> _dt.datetime:
    now = now or _dt.datetime.now(_dt.timezone.utc)
    return now if now.tzinfo else now.replace(tzinfo=_dt.timezone.utc)


def in_window(window: Optional[Dict[str, Any]], now: Optional[_dt.datetime] = None) -> bool:
    """Se adesso, all'ora del campo, la finestra è aperta. `from` incluso, `to`
    escluso; `from` dopo `to` è la finestra che scavalca la mezzanotte."""
    if not window or not window.get("on"):
        return False
    zone = _zone(window["tz"])
    if zone is None:
        return False
    local = _utc(now).astimezone(zone)
    t = local.hour * 60 + local.minute
    start, end = _minutes(window["from"], "from"), _minutes(window["to"], "to")
    return start <= t < end if start < end else (t >= start or t < end)


def window_yields(clock: Optional[Dict[str, Any]]) -> str:
    """Perché la finestra cede davanti a questo orologio, o "" se regge.

    L'orologio del campo (28 dic 2026, `app/clock.py`): la finestra legge
    l'ora di sistema del nodo, e quell'ora vale solo se si è potuta
    confrontare con quella di un altro nodo e non era troppo fuori. Senza
    misura, o con uno scarto più l'incertezza oltre la soglia, la finestra
    non si crede e il giro manda tutto: fra mandare su una linea buona quando
    non si doveva e non mandare mai credendo di star mandando, il secondo
    errore è quello che costa la campagna. `clock` None: nessuno l'ha chiesto
    (le prove pure della finestra), e la finestra regge come prima."""
    if clock is None or clock.get("reliable"):
        return ""
    if not clock.get("known"):
        return ("the window is set aside: this node's clock has never been compared with "
                "another node's, so its hours may be anyone's — the round sends everything, "
                "as without a window, until the two nodes have talked")
    return (f"the window is set aside: {clock.get('why') or 'the clock is too uncertain'} — "
            "the round sends everything, as without a window")


def mode_at(policy: Dict[str, Any], now: Optional[_dt.datetime] = None,
            clock: Optional[Dict[str, Any]] = None) -> str:
    """Che cosa fa un giro adesso: `all`, `graph` o `nothing`. Con `clock`
    (la dichiarazione di `clock.declare`), una finestra davanti a un orologio
    incerto cede e il giro fa `all` (`window_yields`)."""
    if not policy.get("enabled") or not policy.get("peer"):
        return "nothing"
    window = policy.get("window")
    if not window or not window.get("on"):
        return "all"
    if window_yields(clock):
        return "all"
    if in_window(window, now):
        return "all"
    return "graph" if window.get("outside") == "graph" else "nothing"


def _iso(moment: _dt.datetime) -> str:
    return moment.astimezone(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _field(moment: _dt.datetime, window: Optional[Dict[str, Any]]) -> str:
    zone = _zone(window["tz"]) if window and window.get("on") else None
    return moment.astimezone(zone).isoformat(timespec="seconds") if zone else ""


#: Fin dove si cerca il primo giro dentro la finestra: due settimane di giri.
#: Una finestra si apre ogni giorno; se i giri non ci cadono mai è l'intervallo
#: che lo impedisce (per esempio un giorno esatto con la finestra altrove).
_LOOK_AHEAD = _dt.timedelta(days=14)


def next_rounds(policy: Dict[str, Any], *, now: Optional[_dt.datetime] = None,
                first: Optional[_dt.datetime] = None,
                clock: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Quando cade il prossimo giro e che cosa farà; quando cade il primo dentro
    la finestra. `first` è il prossimo giro già programmato dal ciclo (il ciclo
    dorme `every` secondi fra un giro e l'altro); senza, si conta da adesso."""
    now = _utc(now)
    first = _utc(first) if first is not None and _utc(first) >= now else now
    every = _dt.timedelta(seconds=max(30, int(policy.get("every") or AUTO_EVERY)))
    window = policy.get("window")
    out: Dict[str, Any] = {
        "next_round": {"at": _iso(first), "at_field": _field(first, window),
                       "does": mode_at(policy, first, clock),
                       "window_set_aside": (window_yields(clock)
                                            if window and window.get("on") else "")},
        "next_in_window": None}
    if not window or not window.get("on"):
        return out
    tick, limit = first, now + _LOOK_AHEAD
    while tick <= limit:
        if in_window(window, tick):
            out["next_in_window"] = {"at": _iso(tick), "at_field": _field(tick, window)}
            break
        tick += every
    return out
