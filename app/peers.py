"""DOVE STA L'ALTRO NODO — l'indirizzo, che è una cosa diversa dalla fiducia.

════════════════════════════════════════════════════════════════════════════════
## PERCHÉ UN SECONDO REGISTRO, E NON UNA COLONNA IN PIÙ

La lista di fiducia (`app/transfer.py`) dice **chi**: a quale nome corrisponde
quale chiave pubblica. Questo registro dice **dove**: a quale nome corrisponde
quale indirizzo. Sembrano la stessa riga e non lo sono, e tenerle separate
risponde a una domanda precisa — *chi sceglie l'indirizzo?*

Un indirizzo che arrivasse dentro un pacchetto sarebbe un indirizzo scelto da
chi manda il pacchetto. Fidarsi di una chiave è una cosa che un gestore fa una
volta, guardando l'impronta; sapere dove abita quel nodo è una cosa che il
gestore **scrive**, e che nessun messaggio può cambiargli sotto le mani. Se le
due cose stessero nella stessa riga, aggiornare l'una sembrerebbe innocuo
quanto aggiornare l'altra.

Perciò la regola, e si legge in una riga sola di codice: **un indirizzo si
registra solo per un nodo già fidato**. Prima l'impronta, poi la strada.

════════════════════════════════════════════════════════════════════════════════
## DOVE VIVE

Accanto alle persone e alla lista di fiducia (`<registro>/peers.json`), la
convenzione di tutti gli altri registri durevoli di questo server: un gestore
che salva una cosa trova le altre lì vicino. In memoria quando il registro non
ha una casa su disco — un nodo di prova non è un errore, è un nodo senza stato.
"""

from __future__ import annotations

import datetime
import json
import pathlib
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple

from . import transfer

_MEMORY: Dict[str, Dict[str, Any]] = {}


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat()


def _path() -> Optional[pathlib.Path]:
    root = transfer._root()
    return (root / "peers.json") if root is not None else None


def all() -> Dict[str, Dict[str, Any]]:
    path = _path()
    if path is None:
        return dict(_MEMORY)
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8")).get("peers", {})


def _save(peers: Dict[str, Any]) -> None:
    path = _path()
    if path is None:
        _MEMORY.clear()
        _MEMORY.update(peers)
        return
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"peers": peers}, ensure_ascii=False, indent=1, sort_keys=True),
                   encoding="utf-8")
    tmp.replace(path)


def valid_address(text: str) -> Optional[str]:
    """Un indirizzo è una base http(s) senza query e senza frammento.

    Rifiutare la query non è pignoleria: un indirizzo con dentro un token
    sarebbe un segreto scritto in un registro che un gestore guarda ogni
    giorno, e questo nodo non tiene i segreti degli altri. La barra finale si
    toglie una volta qui, così nessuno la deve togliere ogni volta dopo.
    """
    raw = str(text or "").strip()
    if not raw:
        return None
    bits = urllib.parse.urlsplit(raw)
    if bits.scheme not in ("http", "https") or not bits.netloc or bits.query or bits.fragment:
        return None
    return urllib.parse.urlunsplit((bits.scheme, bits.netloc, bits.path.rstrip("/"), "", ""))


def remember(name: str, address: str, by: Optional[str]) -> Dict[str, Any]:
    """Scrive dove abita un nodo **già fidato**.

    L'ordine è la sicurezza: una strada verso un nodo di cui non si conosce la
    chiave è una strada verso chiunque risponda a quell'indirizzo.
    """
    if not transfer.is_trusted_node(name):
        raise ValueError(
            f"«{name}» is not on this node's trust list: add its public key first, "
            "then its address — a road to a node whose key is unknown is a road "
            "to whoever answers there")
    good = valid_address(address)
    if not good:
        raise ValueError(
            "an address is an http(s) base with no query and no fragment, "
            "for example https://em.example.org/em")
    peers = all()
    peers[name] = {"address": good, "added_by": by, "added_at": _now()}
    _save(peers)
    return peers[name]


def forget(name: str) -> bool:
    peers = all()
    if name not in peers:
        return False
    del peers[name]
    _save(peers)
    return True


def address_of(name: str) -> Optional[str]:
    """L'indirizzo di un nodo fidato, o `None`.

    Il controllo della fiducia si rifà **qui**, alla lettura, e non solo alla
    scrittura: un gestore che toglie la fiducia a un nodo si aspetta che smetta
    di essere raggiunto, e non che un indirizzo rimasto in un file lo tenga in
    piedi. Smettere di fidarsi è una sola mossa, e vale subito.
    """
    if not transfer.is_trusted_node(name):
        return None
    got = all().get(name)
    return str(got.get("address")) if got else None


# ── bussare ──────────────────────────────────────────────────────────────────

#: Quanto si aspetta una risposta. Corto di proposito: la domanda è una
#: lettura di possesso su una lista di digest, e un pari che ci mette più di
#: così è un pari da raccontare, non da aspettare. Chi ha una rete da campo sa
#: che aspettare in silenzio è il modo peggiore di fallire.
TIMEOUT = 20


def ask(name: str, refs: List[str], *, sender: str,
        chunk: int = 0, timeout: int = TIMEOUT) -> Tuple[Dict[str, bool], str]:
    """Chiede a un pari quali di questi digest tiene. `(risposta, perché_no)`.

    Il «perché no» è una frase e non un silenzio, per la regola di `reach.py`:
    un guasto senza la sua ragione è una spia rossa che costringe a indovinare.
    Quando la frase c'è, la risposta è vuota e **chi chiama non deve dedurre
    niente** — un pari che non risponde non è un pari che non ha niente.

    La domanda si fa a pagine, perché una stanza con decine di migliaia di
    foto starebbe in un corpo di richiesta che nessuno vuole leggere né
    ricevere; e siccome la risposta non dipende dall'ordine, le pagine si
    possono rifare una per una dopo un'interruzione.
    """
    import urllib.error
    import urllib.request

    from . import reconcile, transfer

    where = address_of(name)
    if not where:
        return {}, (f"«{name}» has no address on this node, or is no longer trusted: "
                    "add its public key and then its address")
    size = chunk or reconcile.MAX_REFS
    want = [str(r) for r in refs if r]
    out: Dict[str, bool] = {}
    for start in range(0, len(want), size):
        page = want[start:start + size]
        envelope = transfer.sealed(reconcile.ASK, sender, refs=page)
        body = json.dumps(envelope, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            f"{where}/v1/sync/ask", data=body, method="POST",
            headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=timeout) as answer:
                told = json.loads(answer.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:          # ha risposto, e ha detto di no
            detail = ""
            try:
                detail = str(json.loads(exc.read().decode("utf-8")).get("detail") or "")
            except Exception:                          # noqa: BLE001
                detail = ""
            return {}, f"{where} answered {exc.code}" + (f": {detail}" if detail else "")
        except Exception as exc:                       # noqa: BLE001 — non ha risposto
            return {}, f"{where} did not answer: {exc}"
        for ref in told.get("held") or []:
            out[str(ref)] = True
        for ref in told.get("missing") or []:
            out.setdefault(str(ref), False)
    return out, ""


def describe() -> Dict[str, Any]:
    peers = all()
    return {"peers": len(peers),
            "kept": "memory" if _path() is None else str(_path()),
            "names": sorted(peers)}
