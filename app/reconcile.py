"""CHI HA CHE COSA — il confronto fra due nodi, prima che un solo byte si muova.

════════════════════════════════════════════════════════════════════════════════
## IL FATTO PER CUI QUESTO FILE ESISTE

Misurato il 18 dicembre 2026 sul nodo acceso (109 rotte): delle tre corsie che
D4.2 §7.1 manda dal nodo da campo a quello istituzionale — operazioni del grafo,
oggetti binari, utenti e ruoli — ci sono già tutte e tre le PORTE. Il replay
delle operazioni dopo un cursore, l'upload riavviabile in cui il file parziale
*è* lo stato, il merge del corpus additivo e per-UUID, i pacchetti di persone
firmati. Quello che non c'era è **il guidatore**: nessuno confronta i due
inventari, e quindi nessuno sa che cosa mandare.

Questo modulo è l'algebra di quel confronto, e soltanto quella.

════════════════════════════════════════════════════════════════════════════════
## PERCHÉ UNA RICONCILIAZIONE E NON UNA SPINTA

Il nodo che manda **chiede** a quello che riceve «di questi digest, quali hai
già?», e manda la differenza. Non tiene un registro di che cosa ha spedito.

Un registro dei trasferimenti sembra la cosa ovvia e invece è il difetto in
attesa: è un secondo posto dove scrivere la verità, e il giorno in cui una
copia fallisce a metà mentre la riga è già scritta, il registro dichiara al
sicuro un file che non c'è. È la stessa specie di guasto che `reach.py` racconta
— una risposta che riporta l'intenzione invece del fatto — e qui si evita per
costruzione: **il nome del contenuto è il contenuto**, quindi la domanda «ce
l'hai?» si può rifare ogni volta a costo quasi nullo, la risposta è sempre
quella vera, e un tentativo ripetuto dopo un guasto non può duplicare niente.

Niente stato, niente da tenere in passo, nessuna finestra in cui mentire.

════════════════════════════════════════════════════════════════════════════════
## LE QUATTRO FAMIGLIE, E LA TERZA È QUELLA CHE SI VUOLE VEDERE

Confrontando ciò che una stanza CITA con ciò che i due nodi TENGONO escono
quattro insiemi, e vanno tenuti distinti perché chiedono quattro cose diverse:

* **`to_send`** — lo cita, ce l'ho io, non ce l'ha lui. È il lavoro.
* **`to_ask`**  — lo cita, ce l'ha lui, non ce l'ho io. La sincronizzazione ha
  due versi: chi torna dal campo porta, e trova anche.
* **`nowhere`** — lo cita e **non ce l'ha nessuno dei due**. Non è un errore del
  trasferimento: è una stanza che parla di byte che non esistono più, e si
  scopre solo guardando. Un guidatore che la ignorasse copierebbe tutto
  correttamente e lascerebbe in piedi una bugia.
* **`both`** — lo cita e ce l'hanno tutti e due. Si conta e non si tocca.

════════════════════════════════════════════════════════════════════════════════
## L'ORDINE IN CUI LE COSE VIAGGIANO, CHE NON È UNA PREFERENZA

Prima i byte, poi la sezione di corpus con diritti e provenienza, poi le
operazioni che citano il digest.

Al contrario, un'operazione che punta a byte che nessuno ha è **un'affermazione
falsa visibile a tutti nella stanza**; dei byte che nessuno cita ancora sono
soltanto un oggetto orfano, che il nodo sa già riconoscere e raccontare
(`GET /v1/admin/assets/orphans`). Fra un errore visibile e un oggetto silenzioso
si sceglie il secondo, e l'ordine segue da lì.

Questo file NON trasferisce niente e non conosce né HTTP né il formato di un
documento: prende insiemi di digest e restituisce insiemi di digest. Chi sa
leggere un em.json e chi sa parlare con un altro nodo stanno altrove, ed è il
motivo per cui questa algebra si prova senza accendere due nodi.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, Iterable, List, Optional

#: Quanti digest si possono chiedere in una volta. Non è una misura di
#: prudenza contro l'abuso — chi chiede è un operatore — ma contro la domanda
#: involontariamente enorme: una stanza con centomila foto farebbe un corpo di
#: richiesta da megabyte e una risposta peggiore. Chi ha di più pagina.
MAX_REFS = 2000

#: Il formato della busta firmata con cui un nodo fa la domanda a un altro.
#: Sta qui e non in `transfer.py` perché è una parola di QUESTO argomento: il
#: meccanismo della firma è là, il vocabolario di chi lo usa è suo.
ASK = "stratigraph-sync-ask"


def inventory(cited: Iterable[str],
              here: Callable[[str], Optional[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """Che cosa questa stanza cita, e di che cosa questo nodo tiene i byte.

    `here(ref)` è la testa dell'oggetto nello store (`head`), o `None` quando il
    nodo non ce l'ha: si chiede allo store e non a un indice, perché un indice
    dice che cosa è stato messo e lo store dice che cosa c'è.

    L'ordine è quello dei digest ordinati, così due nodi che rispondono alla
    stessa domanda producono due liste confrontabili a occhio, e una differenza
    si legge senza ordinare niente.
    """
    out: List[Dict[str, Any]] = []
    for ref in sorted({str(r) for r in cited if r}):
        head = None
        try:
            head = here(ref)
        except Exception:      # noqa: BLE001 — uno store che non risponde
            head = None        #   non ce l'ha: più severo, mai più permissivo
        out.append({
            "ref": ref,
            "here": head is not None,
            "size": (head or {}).get("size"),
            "media_type": (head or {}).get("media_type") or "",
        })
    return out


def held(refs: Iterable[str],
         here: Callable[[str], Optional[Dict[str, Any]]]) -> Dict[str, bool]:
    """Di questi digest, quali tiene questo nodo. La domanda che un pari fa.

    Risponde sul POSSESSO e su niente altro: non dice in quale stanza, chi l'ha
    portato, né che cosa contiene. Ed è una domanda che si può fare soltanto
    sapendo già il digest — cioè avendo i byte, o avendo letto un documento che
    li cita.
    """
    answer: Dict[str, bool] = {}
    for ref in {str(r) for r in refs if r}:
        try:
            answer[ref] = here(ref) is not None
        except Exception:      # noqa: BLE001
            answer[ref] = False
    return answer


def compare(mine: Iterable[Dict[str, Any]],
            theirs: Dict[str, bool]) -> Dict[str, List[str]]:
    """Le quattro famiglie, da ciò che io ho e da ciò che l'altro ha risposto.

    `mine` è quello che `inventory` restituisce; `theirs` è la risposta di
    `held` sull'altro nodo. Un digest che l'altro non ha nominato affatto conta
    come **non suo**: una risposta che tace non è un sì, e trattarla come tale
    sarebbe saltare proprio il file che la sua pagina mancante teneva fuori.
    """
    out: Dict[str, List[str]] = {"to_send": [], "to_ask": [], "nowhere": [], "both": []}
    for row in mine:
        ref = str(row.get("ref") or "")
        if not ref:
            continue
        here = bool(row.get("here"))
        there = bool(theirs.get(ref, False))
        if here and there:
            out["both"].append(ref)
        elif here:
            out["to_send"].append(ref)
        elif there:
            out["to_ask"].append(ref)
        else:
            out["nowhere"].append(ref)
    return out


def bytes_to_move(mine: Iterable[Dict[str, Any]], to_send: Iterable[str]) -> int:
    """Quanti byte costa il lavoro, quando le teste lo sanno dire.

    Serve a dire a chi guarda «sono 4 GB» prima che la corsia dei binari parta,
    perché la Tabella 17 di D4.2 insegna che su un collegamento debole la
    differenza fra un'ora e quattro giorni si decide qui. Una testa senza
    dimensione conta zero e la cifra resta una stima per difetto, dichiarata
    come tale da chi la mostra.
    """
    want = {str(r) for r in to_send}
    return sum(int(row.get("size") or 0) for row in mine
               if str(row.get("ref") or "") in want)
