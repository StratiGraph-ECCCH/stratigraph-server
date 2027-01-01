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

import base64
import datetime
import json
import pathlib
import threading
import time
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


def valid_ca(text: str) -> Optional[str]:
    """La radice con cui si verifica il certificato del pari, in PEM.

    **Perché il nodo deve saperla dichiarare, e non è un caso particolare.**
    D4.2 §6.5 lo dice per tutti: sulla rete di uno scavo non c'è un dominio
    pubblico, quindi i certificati li emette una CA locale. Due nodi da campo
    sono due CA diverse, e un nodo che sapesse parlare solo con chi ha un
    certificato pubblico non saprebbe parlare con nessuno dei suoi pari veri.
    Misurato il 20 dic 2026 fra `mac-dev` e `pi-isn`: `CERTIFICATE_VERIFY_FAILED`,
    e nessuna manopola per rimediare se non toccare a mano il magazzino di
    radici dentro al contenitore — una toppa che il primo riavvio cancella.

    Spegnere la verifica sarebbe l'altra strada, e non si prende: la busta
    firmata dice chi CHIEDE, mentre il canale protegge quello che il pari
    RISPONDE, e una risposta falsificata su quali digest mancano è una
    sincronizzazione che lascia indietro un file. Due cose diverse, due
    salvaguardie diverse, e nessuna delle due paga per l'altra.

    Si accetta solo ciò che somiglia a un certificato e che il modulo `ssl`
    accetta davvero: una radice che non carica è meglio rifiutarla adesso, con
    una frase, che scoprirla la sera che la rete finalmente c'è.
    """
    raw = (text or "").strip()
    if not raw:
        return None
    if "-----BEGIN CERTIFICATE-----" not in raw:
        return None
    import ssl as _ssl
    try:
        ctx = _ssl.create_default_context()
        ctx.load_verify_locations(cadata=raw)
    except Exception:      # noqa: BLE001 — un PEM che non carica non è una radice
        return None
    return raw


def remember(name: str, address: str, by: Optional[str], ca: str = "") -> Dict[str, Any]:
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
    radice = ""
    if (ca or "").strip():
        radice = valid_ca(ca) or ""
        if not radice:
            raise ValueError(
                "the certificate authority does not look like a PEM certificate, "
                "or the ssl module refuses it: paste the peer's root certificate, "
                "the «-----BEGIN CERTIFICATE-----» block included")
    peers[name] = {"address": good, "ca": radice, "added_by": by, "added_at": _now()}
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


def ca_of(name: str) -> str:
    """La radice dichiarata per questo pari, o stringa vuota. Stessa regola
    della strada: un nodo non più fidato non ha né l'una né l'altra."""
    if not transfer.is_trusted_node(name):
        return ""
    got = all().get(name)
    return str((got or {}).get("ca") or "")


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

    **Anche senza niente da chiedere, si bussa lo stesso** (20 dic 2026). Prima
    il ciclo delle pagine girava a vuoto e la risposta tornava senza che nessuno
    avesse parlato con nessuno: una stanza senza file dichiarava il pari
    raggiunto mentre il canale era rotto, ed è successo davvero sul banco
    Mac↔Pi. Una domanda a lista vuota costa un viaggio e trasforma
    «raggiunto» da supposizione in misura.

    **Il canale.** Il contesto TLS si costruisce a ogni chiamata e con la
    radice DICHIARATA per questo pari, quando c'è. Per chiamata e non per
    processo perché un operatore che corregge una radice si aspetta che valga
    subito, e non dopo un riavvio che nessuno gli ha detto di fare.
    """
    held, _awaited, why = ask_plan(name, refs, sender=sender, chunk=chunk, timeout=timeout)
    return held, why


def ask_plan(name: str, refs: List[str], *, sender: str, chunk: int = 0,
             timeout: int = TIMEOUT) -> Tuple[Dict[str, bool], List[str], str]:
    """La stessa domanda di `ask`, e in più quali di quei digest il pari tiene
    **in viaggio** (politica 4: citati da una stanza arrivata «solo il grafo»,
    con i byte ancora qui). `(posseduti, in_viaggio, perché_no)`. Un pari di
    prima non risponde la chiave e la lista resta vuota."""
    from . import reconcile

    where, context, why = _channel(name)
    if why:
        return {}, [], why
    size = chunk or reconcile.MAX_REFS
    want = [str(r) for r in refs if r]
    out: Dict[str, bool] = {}
    awaited: List[str] = []
    for start in range(0, max(len(want), 1), size):
        page = want[start:start + size]
        envelope = transfer.sealed(reconcile.ASK, sender, refs=page)
        sent = time.time()
        told, why = _post(where, "/v1/sync/ask", context,
                          json.dumps(envelope, ensure_ascii=False).encode("utf-8"),
                          {"Content-Type": "application/json"}, timeout)
        if why:
            return {}, [], why
        if start == 0:
            _measure(name, sent, time.time(), told, how="round")
        for ref in told.get("held") or []:
            out[str(ref)] = True
        for ref in told.get("missing") or []:
            out.setdefault(str(ref), False)
        awaited.extend(str(r) for r in told.get("awaited") or [])
    return out, sorted(set(awaited)), ""



def _channel(name: str) -> Tuple[str, Any, str]:
    """`(indirizzo, contesto_tls, perché_no)` per un pari. Il contesto si
    costruisce a ogni chiamata e con la radice DICHIARATA per questo pari:
    un operatore che corregge una radice si aspetta che valga subito."""
    import ssl

    where = address_of(name)
    if not where:
        return "", None, (f"«{name}» has no address on this node, or is no longer trusted: "
                          "add its public key and then its address")
    # the end of the campaign (twinning ticket, E.D. 27 Dec 2026): said here,
    # once, so that the plan, the delivery, the reconciliation and the pull all
    # stop with the same sentence instead of failing in silence
    from . import twinning
    ended = twinning.peer_ended(name)
    if ended:
        return "", None, ended
    radice = ca_of(name)
    context = None
    if where.startswith("https://"):
        context = ssl.create_default_context()
        if radice:
            try:
                context.load_verify_locations(cadata=radice)
            except Exception as exc:      # noqa: BLE001
                return "", None, f"the certificate authority declared for «{name}» will not load: {exc}"
    return where, context, ""


# ── il nome che non si risolve (il pannello «Sincronizzazione», 28 dic 2026) ──
#
# Sulla coppia il Pi non sapeva chiamare il Mac: `mac-dev.local` non si
# risolveva dal contenitore del server, e la frase era «did not answer:
# <urlopen error [Errno -2] Name or service not known>» — vera, e muta su che
# cosa fare. Qui la stessa frase dice QUALE nome, CHE COSA ha risposto la
# risoluzione, e le due strade: l'indirizzo numerico o un nome che questa
# macchina sa risolvere. Detta una volta, la ripetono il piano, la consegna, il
# giro automatico, la riconciliazione e il ritiro, perché passano tutti di qui.

#: Quanto si aspetta la risoluzione di un nome nella bussata: un nome `.local`
#: che nessuno annuncia fa aspettare il resolver di sistema per secondi, e la
#: bussata deve tornare con una frase, non restare appesa.
RESOLVE_TIMEOUT = 5.0


def _is_numeric(host: str) -> bool:
    import ipaddress
    try:
        ipaddress.ip_address(host.strip("[]"))
        return True
    except ValueError:
        return False


def name_hint(host: str) -> str:
    """Che cosa fare quando un nome non si risolve da qui: una frase."""
    local = host.lower().endswith(".local")
    why = ("A «.local» name is answered by mDNS (Bonjour on a Mac, avahi on Linux), which "
           "often does not reach inside a container or across a router. " if local else "")
    return (why + "Write the peer's numeric address instead (PUT /v1/admin/peers/{name}, e.g. "
            "https://192.168.1.20:8443/em) — then the certificate check wants a certificate "
            "that names that address, and if it does not, the next knock says so — or make "
            f"«{host}» resolvable on this machine (an entry in the hosts file of the server, "
            "or of its container).")


def resolve(host: str, timeout: float = RESOLVE_TIMEOUT) -> Dict[str, Any]:
    """Che cosa risponde la risoluzione di un nome, DA QUESTO PROCESSO — cioè
    dal contenitore del server, che è quello che chiama davvero e che può non
    vedere l'mDNS che il computer ospite vede. `{host, numeric, ok,
    addresses, error}`."""
    import concurrent.futures
    import socket

    host = str(host or "")
    if not host:
        return {"host": "", "numeric": False, "ok": False, "addresses": [],
                "error": "the address names no host"}
    if _is_numeric(host):
        return {"host": host, "numeric": True, "ok": True, "addresses": [host.strip("[]")],
                "error": ""}
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    try:
        found = pool.submit(socket.getaddrinfo, host, None).result(timeout=timeout)
        addresses = sorted({str(row[4][0]) for row in found})
        return {"host": host, "numeric": False, "ok": bool(addresses),
                "addresses": addresses, "error": "" if addresses else "no address"}
    except concurrent.futures.TimeoutError:
        return {"host": host, "numeric": False, "ok": False, "addresses": [],
                "error": f"no answer from the resolver in {timeout:g} s"}
    except OSError as exc:
        return {"host": host, "numeric": False, "ok": False, "addresses": [],
                "error": str(exc)}
    finally:
        pool.shutdown(wait=False)


def did_not_answer(where: str, exc: BaseException) -> str:
    """La frase di un pari che non ha risposto. Quando la ragione è un nome
    che non si risolve, lo dice per nome, con ciò che il resolver ha risposto e
    con le strade per uscirne; altrimenti la frase di sempre."""
    import socket
    import urllib.error

    import ssl

    reason = getattr(exc, "reason", None) if isinstance(exc, urllib.error.URLError) else exc
    if isinstance(reason, ssl.SSLCertVerificationError):
        # `urlopen` wraps the refused certificate in a URLError, so the branch
        # that names the certificate in `_post` never fired: the Pi at its
        # numeric address said «did not answer» while it HAD answered
        # (measured on 27 Dec 2026, panel lab run)
        return (f"{where} answered, and its certificate was refused "
                f"({reason.verify_message or reason}). A field node signs with its own "
                "certificate authority: declare the peer's root certificate together with its "
                "address, and this node will trust that one. At a numeric address the "
                "certificate must also name that address.")
    if isinstance(reason, socket.gaierror):
        host = urllib.parse.urlsplit(where).hostname or where
        return (f"{where} did not answer: the name «{host}» does not resolve from this node "
                f"(the resolver said: {reason}). {name_hint(host)}")
    return f"{where} did not answer: {exc}"


def knock(name: str, *, sender: str, timeout: int = TIMEOUT) -> Dict[str, Any]:
    """La bussata di prova del gemellaggio: il nome si risolve? il pari
    risponde, e accetta la nostra busta? Una domanda a lista vuota (`ask_plan`
    con niente da chiedere: un viaggio, e «raggiunto» diventa una misura).
    Non muove niente."""
    import time

    where = address_of(name) or ""
    out: Dict[str, Any] = {"name": name, "address": where, "trusted": transfer.is_trusted_node(name),
                           "reached": False, "why": "", "seconds": 0.0, "resolution": None,
                           "hint": "", "space": None, "clock": None}
    if not where:
        _w, _c, out["why"] = _channel(name)
        return out
    host = urllib.parse.urlsplit(where).hostname or ""
    out["resolution"] = resolve(host)
    started = time.monotonic()
    told, why = _knock_once(name, sender, timeout)
    out["seconds"] = round(time.monotonic() - started, 3)
    out["reached"], out["why"] = not why, why
    # the clock (28 Dec 2026): how far this node's clock is from the peer's,
    # measured on this very knock — or why it is not known
    from . import clock
    out["clock"] = clock.declare(node=sender) if not why else None
    # how much room the peer has for files (MICRO «un solo posto per fare
    # coppia», 28 Dec 2026): measured BY THE PEER on its own disk and said in
    # its answer. A peer older than this does not say, and then it is not
    # known — never guessed
    if not why:
        space = told.get("space")
        out["space"] = space if isinstance(space, dict) else {
            "known": False, "where": "",
            "why": f"«{name}» did not say how much room it has: its version is older than this question"}
    if not out["resolution"]["ok"]:
        out["hint"] = name_hint(host)
    return out


def _knock_once(name: str, sender: str, timeout: int) -> Tuple[Dict[str, Any], str]:
    """The knock's one trip: the signed question with no digests (what
    `ask_plan` does for an empty list), plus `space: true` — tell me how much
    room you have for files. One trip, nothing moved."""
    from . import reconcile

    where, context, why = _channel(name)
    if why:
        return {}, why
    envelope = transfer.sealed(reconcile.ASK, sender, refs=[], space=True)
    sent = time.time()
    told, why = _post(where, "/v1/sync/ask", context,
                      json.dumps(envelope, ensure_ascii=False).encode("utf-8"),
                      {"Content-Type": "application/json"}, timeout)
    if not why:
        _measure(name, sent, time.time(), told, how="knock")
    return told, why


def _measure(name: str, sent: float, received: float, told: Any, *,
             how: str) -> Optional[Dict[str, Any]]:
    """Lo scarto fra il nostro orologio e quello del pari, da una domanda già
    fatta (l'orologio del campo, 28 dic 2026: `app/clock.py`): l'ora di qui
    prima e dopo il viaggio, l'ora del pari dalla risposta (`now`) o dalla sua
    intestazione `Date`. Una misura che non si scrive non ferma niente: la
    conversazione è andata comunque."""
    from . import clock

    try:
        return clock.observe(name, sent=sent, received=received, answer=told,
                             date_header=str(getattr(_LAST, "date", "") or ""), how=how)
    except Exception:          # noqa: BLE001 — un registro che non si scrive non ferma il giro
        return None


def _post_raw(where: str, path: str, context: Any, body: bytes, headers: Dict[str, str],
              timeout: int) -> Tuple[Optional[bytes], str]:
    """Come `_post`, per una risposta che sono byte (il ritiro di un file)."""
    import ssl
    import urllib.error
    import urllib.request

    request = urllib.request.Request(f"{where}{path}", data=body, method="POST",
                                     headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout, context=context) as answer:
            return answer.read(), ""
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = str(json.loads(exc.read().decode("utf-8")).get("detail") or "")
        except Exception:                          # noqa: BLE001
            detail = ""
        return None, f"{where} answered {exc.code}" + (f": {detail}" if detail else "")
    except ssl.SSLCertVerificationError as exc:
        return None, (f"{where} answered, and its certificate was refused "
                      f"({exc.verify_message or exc}): declare the peer's root certificate")
    except Exception as exc:                       # noqa: BLE001
        return None, did_not_answer(where, exc)


#: the `Date` header of the last answer `_post` read, in this thread (the clock
#: of the field, 28 Dec 2026): the peer's time to the second, from any version
#: of it. A thread-local and not a return value, so that `_post` keeps the
#: shape every test double of it has
_LAST = threading.local()


def _post(where: str, path: str, context: Any, body: bytes, headers: Dict[str, str],
          timeout: int) -> Tuple[Dict[str, Any], str]:
    """Una richiesta a un pari. `(risposta, perché_no)`, e il perché è una frase."""
    import ssl
    import urllib.error
    import urllib.request

    request = urllib.request.Request(f"{where}{path}", data=body, method="POST",
                                     headers=headers)
    _LAST.date = ""
    try:
        with urllib.request.urlopen(request, timeout=timeout, context=context) as answer:
            heads = getattr(answer, "headers", None)
            _LAST.date = str(heads.get("Date") or "") if heads is not None else ""
            return json.loads(answer.read().decode("utf-8") or "{}"), ""
    except urllib.error.HTTPError as exc:          # ha risposto, e ha detto di no
        detail = ""
        try:
            detail = str(json.loads(exc.read().decode("utf-8")).get("detail") or "")
        except Exception:                          # noqa: BLE001
            detail = ""
        return {}, f"{where} answered {exc.code}" + (f": {detail}" if detail else "")
    except ssl.SSLCertVerificationError as exc:    # la radice, detta per nome
        return {}, (f"{where} answered, and its certificate was refused ({exc.verify_message or exc}). "
                    f"A field node signs with its own certificate authority: declare the peer's "
                    f"root certificate together with its address, and this node will trust that one.")
    except Exception as exc:                       # noqa: BLE001 — non ha risposto
        return {}, did_not_answer(where, exc)


# ── consegnare (il guidatore, 24 dic 2026: `app/delivery.py`) ────────────────

#: Quanto si aspetta la consegna di un file: un minuto, più due secondi per
#: megabyte — su una linea da campo a 4 Mbit/s un file da 30 MB ne vuole una
#: sessantina, e un tempo fisso o fa cadere i grandi o aspetta troppo i piccoli.
def _bytes_timeout(size: int) -> int:
    return 60 + 2 * (int(size or 0) // 1_000_000)


# ── i file grandi (MICRO, 28 dic 2026): a flusso, a pezzi, ripresi ───────────
#
# Prima `send_bytes` riceveva il file intero in `data` e lo mandava in una POST
# con un tempo di `60 s + 2 s/MB`: 6,58 GB nella memoria del processo, e una
# linea caduta a 6 GB ripartiva da zero. Adesso `send_file` chiede al pari
# «dove sei arrivato?» (`POST /v1/sync/bytes/offset`) e manda il resto a pezzi
# (`PATCH /v1/sync/bytes`), ognuno letto dalla casa dei byte a fette di
# `READ_SLICE` e scritto sul filo man mano: in memoria c'è una fetta.

#: Quanti byte per pezzo (una richiesta). Abbastanza grande perché il costo di
#: una richiesta non conti, abbastanza piccolo perché un proxy con un tetto al
#: corpo non lo rifiuti e perché ogni pezzo confermato sia un punto da cui si
#: riparte anche se il ricevente perde la connessione senza accorgersene.
PIECE = 64 * 1024 * 1024

#: Quanti byte per lettura dalla casa dei byte: il tetto di memoria del mittente.
READ_SLICE = 4 * 1024 * 1024

#: [scelta] Il silenzio concesso: nessun byte scritto o letto per tanti secondi,
#: e la linea si dà per caduta. Non la durata: su una linea da campo un file da
#: 6,58 GB può legittimamente durare ore, e finché i byte camminano si aspetta.
#: `EM_SYNC_SILENCE` per cambiarlo.
SILENCE = 120


def silence_seconds() -> int:
    import os
    try:
        got = int(os.environ.get("EM_SYNC_SILENCE") or SILENCE)
    except ValueError:
        got = SILENCE
    return got if got > 0 else SILENCE


def _answer_wait(size: int) -> int:
    """Quanto si aspetta la risposta al pezzo che COMPLETA un file: il pari
    rilegge il file per lo sha256 (se è stato ripreso) e lo passa alla casa
    dei byte, e intanto sulla linea non passa niente. Cinque minuti più un
    secondo ogni 10 MB (6,58 GB → ~16 minuti): largo di proposito, perché
    se scade non si perde niente — la domanda del giro dopo trova il file già
    conservato e risponde `held`."""
    return 300 + int(size or 0) // 10_000_000


def _stream_request(where: str, path: str, context: Any, method: str, headers: Dict[str, str],
                    chunks: Any, length: int, *, silence: int, answer_wait: int
                    ) -> Tuple[int, Dict[str, str], bytes, str]:
    """Una richiesta il cui corpo è un iteratore di fette, scritte sul filo una
    alla volta. `(stato, intestazioni, corpo, perché_no)`; `stato` 0 quando il
    pari non ha risposto (allora `perché_no` dice che cosa è successo).

    `http.client` e non `urllib`: il tempo del socket è il silenzio della linea
    mentre si manda, e un altro tempo, più largo, mentre il pari finisce il file
    e prepara la risposta. `urllib` ha un tempo solo. (I proxy dell'ambiente
    non si usano: i pari stanno sulla rete del cantiere o sono indirizzi
    dichiarati, come per le altre porte non si è mai passati da un proxy.)"""
    import http.client
    import socket

    bits = urllib.parse.urlsplit(where)
    host = bits.hostname or ""
    if bits.scheme == "https":
        conn: Any = http.client.HTTPSConnection(host, bits.port or 443, timeout=silence,
                                                context=context)
    else:
        conn = http.client.HTTPConnection(host, bits.port or 80, timeout=silence)
    try:
        conn.putrequest(method, f"{bits.path}{path}", skip_accept_encoding=True)
        for key, value in headers.items():
            conn.putheader(key, value)
        conn.putheader("Content-Length", str(int(length)))
        conn.endheaders()
        for chunk in chunks:
            if chunk:
                conn.send(chunk)
        if conn.sock is not None:
            conn.sock.settimeout(answer_wait)
        answer = conn.getresponse()
        body = answer.read()
        return answer.status, {k.lower(): v for k, v in answer.getheaders()}, body, ""
    except _Unreadable:
        raise
    except socket.timeout:
        return 0, {}, b"", (f"{where} went silent: no byte moved for {silence} s "
                            "(the line dropped, or the peer stopped)")
    except Exception as exc:                       # noqa: BLE001 — non ha risposto
        import ssl
        if isinstance(exc, ssl.SSLCertVerificationError):
            return 0, {}, b"", (f"{where} answered, and its certificate was refused "
                                f"({exc.verify_message or exc}): declare the peer's root certificate")
        return 0, {}, b"", did_not_answer(where, exc)
    finally:
        conn.close()


def _stream_answer(where: str, path: str, context: Any, headers: Dict[str, str], body: bytes,
                   write: Any, *, silence: int, slice_size: int
                   ) -> Tuple[int, Dict[str, str], bytes, int, str]:
    """Il verso del ritiro (28 dic 2026): una domanda piccola, e una RISPOSTA
    che sono byte, letti a fette di `slice_size` e passati a `write` man mano.
    `(stato, intestazioni, corpo_se_non_200, byte_scritti, perché_no)`.

    `write` si chiama solo con una risposta 200: un rifiuto (un pari vecchio,
    un file non concesso) non scrive niente. Il tempo del socket è il silenzio
    della linea, come per `_stream_request`: finché i byte camminano si aspetta.
    Un'eccezione di `write` (il disco pieno) risale a chi chiama."""
    import http.client
    import socket

    bits = urllib.parse.urlsplit(where)
    host = bits.hostname or ""
    if bits.scheme == "https":
        conn: Any = http.client.HTTPSConnection(host, bits.port or 443, timeout=silence,
                                                context=context)
    else:
        conn = http.client.HTTPConnection(host, bits.port or 80, timeout=silence)
    written = 0
    try:
        conn.putrequest("POST", f"{bits.path}{path}", skip_accept_encoding=True)
        for key, value in headers.items():
            conn.putheader(key, value)
        conn.putheader("Content-Length", str(len(body)))
        conn.endheaders()
        conn.send(body)
        answer = conn.getresponse()
        told = {k.lower(): v for k, v in answer.getheaders()}
        if answer.status != 200:
            return answer.status, told, answer.read(), 0, ""
        while True:
            data = answer.read(slice_size)
            if not data:
                break
            write(data)
            written += len(data)
        promised = told.get("content-length")
        if promised is not None and promised.isdigit() and written < int(promised):
            # the connection closed before the length it promised: on a line
            # that drops, `http.client` gives the short body, not an error
            return 0, told, b"", written, (f"{where} stopped in the middle of the answer "
                                           f"({written} of {promised} bytes)")
        return 200, told, b"", written, ""
    except socket.timeout:
        return 0, {}, b"", written, (f"{where} went silent: no byte moved for {silence} s "
                                     "(the line dropped, or the peer stopped)")
    except (OSError, http.client.HTTPException) as exc:
        import ssl
        if isinstance(exc, ssl.SSLCertVerificationError):
            return 0, {}, b"", written, (f"{where} answered, and its certificate was refused "
                                         f"({exc.verify_message or exc}): declare the peer's "
                                         "root certificate")
        if isinstance(exc, http.client.IncompleteRead) or written:
            return 0, {}, b"", written, f"{where} stopped in the middle of the answer ({exc})"
        return 0, {}, b"", written, did_not_answer(where, exc)
    finally:
        conn.close()


def _detail(body: bytes) -> str:
    try:
        got = json.loads(body.decode("utf-8") or "{}")
    except Exception:                              # noqa: BLE001
        return ""
    return str(got.get("detail") or "") if isinstance(got, dict) else ""


#: La frase di un pari che non conosce i pezzi. Detta una volta, la stessa
#: per la domanda e per il pezzo.
OLD_PEER = ("{where} does not know the delivery in pieces (it answered {code} to {door}): it is "
            "older than 28 Dec 2026. Nothing was written there. Update that node; until then a "
            "file is sent to it whole, in one request, and a cut line starts it again from zero.")


#: La frase di un istituzionale che non conosce il ritiro a pezzi (28 dic 2026).
OLD_PULL = ("{where} does not know the pull in pieces (it answered 400 to the step `piece`): it "
            "is older than 28 Dec 2026. The file came whole, in one request, streamed to this "
            "disk; a cut line starts it again from zero. Update that node to resume inside a file.")


class Transport:
    """Il trasporto del guidatore verso UN pari: le quattro chiamate, firmate.

    Ognuna torna `(risposta, perché_no)` come `ask`: chi guida non deve
    dedurre niente da un silenzio."""

    def __init__(self, name: str, *, sender: str, timeout: int = TIMEOUT):
        self.name = name
        self.sender = sender
        self.timeout = timeout

    def ask(self, refs: List[str]) -> Tuple[Dict[str, bool], str]:
        return ask(self.name, refs, sender=self.sender, timeout=self.timeout)

    def ask_plan(self, refs: List[str]) -> Tuple[Dict[str, bool], List[str], str]:
        return ask_plan(self.name, refs, sender=self.sender, timeout=self.timeout)

    def _json(self, path: str, fmt: str, timeout: int, **fields: Any) -> Tuple[Dict[str, Any], str]:
        where, context, why = _channel(self.name)
        if why:
            return {}, why
        envelope = transfer.sealed(fmt, self.sender, **fields)
        return _post(where, path, context,
                     json.dumps(envelope, ensure_ascii=False).encode("utf-8"),
                     {"Content-Type": "application/json"}, timeout)

    def send_bytes(self, *, room_id: str, ref: str, size: int, media_type: str,
                   data: bytes) -> Tuple[Dict[str, Any], str]:
        import base64

        from . import delivery
        where, context, why = _channel(self.name)
        if why:
            return {}, why
        envelope = transfer.sealed(delivery.BYTES, self.sender, room=room_id, ref=ref,
                                   size=int(size), media_type=media_type or "")
        header = base64.b64encode(json.dumps(envelope, ensure_ascii=False)
                                  .encode("utf-8")).decode("ascii")
        return _post(where, "/v1/sync/bytes", context, data,
                     {"Content-Type": "application/octet-stream",
                      delivery.ENVELOPE_HEADER: header}, _bytes_timeout(size))

    def bytes_offset(self, *, room_id: str, ref: str, size: int, media_type: str
                     ) -> Tuple[Dict[str, Any], str, int]:
        """«Dove sei arrivato con questo file?» `(risposta, perché_no, codice)`;
        il codice HTTP serve a riconoscere un pari vecchio (404)."""
        from . import delivery
        where, context, why = _channel(self.name)
        if why:
            return {}, why, 0
        envelope = transfer.sealed(delivery.BYTES_AT, self.sender, room=room_id, ref=ref,
                                   size=int(size), media_type=media_type or "")
        body = json.dumps(envelope, ensure_ascii=False).encode("utf-8")
        code, _h, raw, why = _stream_request(
            where, "/v1/sync/bytes/offset", context, "POST",
            {"Content-Type": "application/json"}, [body], len(body),
            silence=self.timeout, answer_wait=self.timeout)
        if why:
            return {}, why, 0
        if code != 200:
            detail = _detail(raw)
            return {}, f"{where} answered {code}" + (f": {detail}" if detail else ""), code
        try:
            return json.loads(raw.decode("utf-8") or "{}"), "", code
        except ValueError:
            return {}, f"{where} answered the offset question with something that is not JSON", code

    def send_file(self, *, room_id: str, ref: str, size: int, media_type: str,
                  reader: Any, piece: int = 0, slice_size: int = 0,
                  silence: int = 0) -> Tuple[Dict[str, Any], str]:
        """Un file verso il pari, a flusso e ripreso dove il pari è arrivato.

        `reader(start, length)` dà i byte della casa (`read_range`); il file non
        è mai in memoria tutto insieme. Torna `(risposta, perché_no)`, e la
        risposta dice sempre — anche quando c'è un perché no — `arrived` (i
        byte che il pari tiene), `resumed_from` (l'offset da cui questo invio è
        ripartito, `None` se da zero), `bytes_moved`, `stored`, `resumable`.

        Un file più piccolo di un pezzo va intero, a flusso, dalla porta di
        sempre (una richiesta sola). Un pari che non conosce i pezzi (404 alla
        domanda): anche un file grande gli va **intero, a flusso**, dalla porta
        di sempre (che verifica il digest e non conserva niente di sbagliato),
        e `resumable: false` con `note` lo dicono."""
        from . import delivery
        where, context, why = _channel(self.name)
        out: Dict[str, Any] = {"arrived": 0, "resumed_from": None, "bytes_moved": 0,
                               "stored": False, "resumable": True}
        if why:
            return out, why
        piece = piece or PIECE
        slice_size = slice_size or READ_SLICE
        silence = silence or silence_seconds()
        size = int(size)

        if size < piece:
            # [scelta] a file smaller than one piece goes whole, streamed, through
            # the door of always: one request and not two (a room of 8178 photos
            # must not pay a question per photo), any peer understands it, and a
            # cut costs at most one piece — the same a resumed file can lose
            out["resumable"] = False
            return self._send_whole(where, context, out, room_id=room_id, ref=ref, size=size,
                                    media_type=media_type, reader=reader,
                                    slice_size=slice_size, silence=silence, old_peer=False)
        told, why, code = self.bytes_offset(room_id=room_id, ref=ref, size=size,
                                            media_type=media_type)
        if code == 404:
            out["resumable"] = False
            return self._send_whole(where, context, out, room_id=room_id, ref=ref, size=size,
                                    media_type=media_type, reader=reader,
                                    slice_size=slice_size, silence=silence, old_peer=True)
        if why:
            return out, why
        if told.get("held"):
            out["arrived"] = size
            return out, ""
        offset = int(told.get("offset") or 0)
        if offset < 0 or offset > size:
            return out, f"{where} says it holds {offset} bytes of a {size}-byte file: not believed"
        out["arrived"] = offset
        if offset:
            out["resumed_from"] = offset
        conflicts = 0
        waited = 0.0
        while True:
            end = min(size, offset + piece)
            envelope = transfer.sealed(delivery.BYTES_PIECE, self.sender, room=room_id, ref=ref,
                                       size=size, media_type=media_type or "", offset=offset)
            header = base64.b64encode(json.dumps(envelope, ensure_ascii=False)
                                      .encode("utf-8")).decode("ascii")
            sent = [0]

            def slices(start: int = offset, stop: int = end):
                at = start
                while at < stop:
                    data = reader(at, min(slice_size, stop - at))
                    if not data:
                        raise _Unreadable(at)
                    at += len(data)
                    sent[0] += len(data)
                    yield data

            try:
                code, headers, raw, why = _stream_request(
                    where, "/v1/sync/bytes", context, "PATCH",
                    {"Content-Type": "application/octet-stream",
                     delivery.ENVELOPE_HEADER: header, "Upload-Offset": str(offset)},
                    slices(), end - offset, silence=silence,
                    answer_wait=_answer_wait(size) if end >= size else silence)
            except _Unreadable as gone:
                return out, (f"{ref} stopped being readable here at byte {gone.at}: "
                             "the piece was not finished, the peer keeps what it had")
            if why:
                # the peer keeps what arrived of this piece: the next question
                # counts it — `arrived` stays the confirmed offset, «at least»
                if sent[0]:
                    why = (f"the line dropped during the piece from byte {offset} of {ref} "
                           f"({sent[0]} of {end - offset} bytes written): {why}. The peer keeps "
                           f"at least {offset} bytes; the next round asks and resumes from there.")
                return out, why
            if code == 405:
                out["resumable"] = False
                return out, OLD_PEER.format(where=where, code=code, door="PATCH /v1/sync/bytes")
            try:
                answer = json.loads(raw.decode("utf-8") or "{}")
            except ValueError:
                answer = {}
            if code == 409 and answer.get("busy") and waited < silence + 30:
                # the peer is still writing an earlier piece of this file —
                # ours, from before a cut it has not noticed yet. It gives up
                # after its own silence, and then the piece goes on: wait.
                pause = min(10.0, 0.5 * (2 ** min(conflicts, 5)))
                conflicts += 1
                time.sleep(pause)
                waited += pause
                continue
            if code == 409 and not answer.get("busy") and conflicts < 3:
                conflicts += 1
                theirs = int(answer.get("offset", headers.get("upload-offset", offset)) or 0)
                if 0 <= theirs <= size:
                    offset = theirs
                    out["arrived"] = offset
                    continue
            if code != 200:
                detail = str(answer.get("detail") or "")
                if "offset" in answer:
                    out["arrived"] = int(answer.get("offset") or 0)
                return out, f"{where} answered {code}" + (f": {detail}" if detail else "")
            conflicts = 0
            waited = 0.0
            out["bytes_moved"] += sent[0]
            if answer.get("already"):
                out["arrived"] = size
                return out, ""
            offset = int(answer.get("offset") or end)
            out["arrived"] = offset
            if answer.get("complete") or offset >= size:
                out["stored"] = bool(answer.get("stored"))
                return out, ""

    def _send_whole(self, where: str, context: Any, out: Dict[str, Any], *, room_id: str,
                    ref: str, size: int, media_type: str, reader: Any, slice_size: int,
                    silence: int, old_peer: bool) -> Tuple[Dict[str, Any], str]:
        """La porta di sempre (`POST /v1/sync/bytes`), ma a flusso: per un file
        più piccolo di un pezzo, e per un pari che non conosce i pezzi
        (`old_peer`). Il pari verifica il digest e, se la linea cade, non
        conserva niente: il giro dopo riparte da zero, e per un pari vecchio
        la frase lo dice."""
        from . import delivery
        envelope = transfer.sealed(delivery.BYTES, self.sender, room=room_id, ref=ref,
                                   size=int(size), media_type=media_type or "")
        header = base64.b64encode(json.dumps(envelope, ensure_ascii=False)
                                  .encode("utf-8")).decode("ascii")
        sent = [0]

        def slices():
            at = 0
            while at < size:
                data = reader(at, min(slice_size, size - at))
                if not data:
                    raise _Unreadable(at)
                at += len(data)
                sent[0] += len(data)
                yield data

        try:
            code, _h, raw, why = _stream_request(
                where, "/v1/sync/bytes", context, "POST",
                {"Content-Type": "application/octet-stream", delivery.ENVELOPE_HEADER: header},
                slices(), size, silence=silence, answer_wait=_answer_wait(size))
        except _Unreadable as gone:
            return out, f"{ref} stopped being readable here at byte {gone.at}"
        old = OLD_PEER.format(where=where, code=404, door="POST /v1/sync/bytes/offset") \
            if old_peer else ""
        if why:
            return out, f"{why}. {old}" if old else why
        if code != 200:
            detail = _detail(raw)
            said = f"{where} answered {code}" + (f": {detail}" if detail else "")
            return out, f"{said}. {old}" if old else said
        try:
            answer = json.loads(raw.decode("utf-8") or "{}")
        except ValueError:
            answer = {}
        out["bytes_moved"] = sent[0]
        out["arrived"] = size
        out["stored"] = bool(answer.get("stored"))
        if old:
            out["note"] = old
        return out, ""

    def send_corpus(self, section: Dict[str, Any]) -> Tuple[Dict[str, Any], str]:
        from . import delivery
        return self._json("/v1/sync/corpus", delivery.CORPUS, 120, section=section)

    def send_room(self, record: Dict[str, Any]) -> Tuple[Dict[str, Any], str]:
        from . import delivery
        return self._json("/v1/sync/room", delivery.ROOM, 120, **record)

    def send_access(self, rooms: List[Dict[str, Any]]) -> Tuple[Dict[str, Any], str]:
        """La corsia degli accessi (E.D., 1 gen 2027): le persone di una o più
        stanze, e niente altro. Trenta secondi e non centoventi: è una busta di
        qualche centinaio di byte, e su una linea morta il giro non deve
        aspettare due minuti in più per saperlo."""
        from . import delivery
        return self._json("/v1/sync/access", delivery.ACCESS, 30, rooms=rooms)

    # ── i timbri (MICRO-DTC5): la stessa domanda, la porta del corpus ────────

    def ask_stamps(self, pairs: List[List[str]], digests: List[str]
                   ) -> Tuple[Optional[Dict[str, Any]], str]:
        """Quali timbri (e quali voci di storia delle parole) il pari tiene.

        La domanda è quella dei file (`POST /v1/sync/ask`) con due chiavi in più.
        Un pari vecchio le ignora e risponde senza `stamps`: allora torna
        `(None, '')`, che vuol dire «non conosce la sezione», non «non ha niente»."""
        from . import reconcile
        where, context, why = _channel(self.name)
        if why:
            return None, why
        size = reconcile.MAX_REFS
        stamps: List[Dict[str, Any]] = []
        words: Dict[str, List[str]] = {}
        total = max(len(pairs), len(digests), 1)
        for start in range(0, total, size):
            envelope = transfer.sealed(reconcile.ASK, self.sender, refs=[],
                                       stamps=pairs[start:start + size],
                                       words=digests[start:start + size])
            told, why = _post(where, "/v1/sync/ask", context,
                              json.dumps(envelope, ensure_ascii=False).encode("utf-8"),
                              {"Content-Type": "application/json"}, self.timeout)
            if why:
                return None, why
            if told.get("stamps") is None:
                return None, ""
            stamps.extend(told.get("stamps") or [])
            words.update(told.get("words") or {})
        return {"stamps": stamps, "words": words}, ""

    def reconcile_people(self, people: List[Dict[str, Any]],
                         **travel: Any) -> Tuple[Dict[str, Any], str]:
        """Le persone non verificate di questo nodo, presentate al pari (E.D.,
        26 dic 2026). La risposta è una busta firmata (`transfer.ATTEST`): chi
        chiama la apre e ci crede solo se viene da un nodo fidato.

        `travel` (1 gen 2027, `app/travelling.py`): le righe della persona che
        viaggia (`travel`, `travel_ids`), nella stessa busta; un pari di prima
        le ignora."""
        return self._json("/v1/sync/people", transfer.RECONCILE, 60, people=people, **travel)

    def person_picture(self, orcid: str, sha: str,
                       jpeg_b64: Optional[str] = None) -> Tuple[Dict[str, Any], str]:
        """L'immagine di una persona che viaggia, una per richiesta e per ultima
        (1 gen 2027): con `jpeg_b64` la dà, senza la chiede. La risposta è una
        busta firmata dal pari chiamato (`transfer.PICTURE_BACK`)."""
        fields: Dict[str, Any] = {"orcid": orcid, "sha": sha}
        if jpeg_b64:
            fields["jpeg"] = jpeg_b64
        answer, why = self._json("/v1/sync/people/picture", transfer.PICTURE, 60, **fields)
        if why:
            return {}, why
        good, why, payload = transfer.opened_from(answer, transfer.PICTURE_BACK, self.name)
        if not good:
            return {}, f"the answer was not taken: {why}"
        if payload.get("orcid") != orcid or payload.get("sha") != sha:
            return {}, "the answer is not for the picture asked: not taken"
        return payload, ""

    # ── il ritiro (E.D., 27 dic 2026): il campo chiama e si porta a casa ─────

    def pull(self, step: str, room_id: str, **fields: Any) -> Tuple[Dict[str, Any], str]:
        """Un passo del ritiro (`plan`, `stamps`, `corpus`, `room`). La risposta è
        una busta firmata dal pari: si apre con la chiave fidata sotto il nome
        CHIAMATO (`transfer.opened_from`) e si crede solo così, perché porta il
        grafo e i diritti che questo nodo scriverà."""
        from . import delivery
        answer, why = self._json("/v1/sync/pull", delivery.PULL, 120, step=step,
                                 room=room_id, **fields)
        if why:
            return {}, why
        good, why, payload = transfer.opened_from(answer, delivery.PULLED, self.name)
        if not good:
            return {}, f"the answer was not taken: {why}"
        if payload.get("step") != step or payload.get("room") != room_id:
            return {}, "the answer is not for the question asked (step or room differ): not taken"
        return payload, ""

    def pull_bytes(self, room_id: str, ref: str, size: int = 0) -> Tuple[Optional[bytes], str]:
        """I byte di un file, dal pari. Si verificano col digest da chi chiama."""
        from . import delivery
        where, context, why = _channel(self.name)
        if why:
            return None, why
        envelope = transfer.sealed(delivery.PULL, self.sender, step="bytes", room=room_id,
                                   ref=ref)
        return _post_raw(where, "/v1/sync/pull", context,
                         json.dumps(envelope, ensure_ascii=False).encode("utf-8"),
                         {"Content-Type": "application/json"}, _bytes_timeout(size))

    def take_file(self, *, room_id: str, ref: str, size: int, media_type: str,
                  keeper: Any, piece: int = 0, slice_size: int = 0,
                  silence: int = 0) -> Tuple[Dict[str, Any], str]:
        """Un file DAL pari, a flusso e ripreso dove questo nodo è arrivato (28 dic 2026).

        Lo specchio di `send_file`. Qui la domanda «dove sei arrivato?» non va
        sul filo: il mezzo file è su QUESTO disco, e `keeper` (un
        `uploads.PartialKeeper`) la risposta la sa. Al pari si chiede il resto
        a pezzi (`step: piece`, `offset`, `length`), e ogni pezzo scende a
        fette di `READ_SLICE` dentro il mezzo file: il file intero non è mai in
        memoria. Alla fine lo sha256, e la casa dei byte.

        Un file più piccolo di un pezzo scende intero, a flusso, dal passo di
        sempre (`step: bytes`): una richiesta sola. Un pari che non conosce i
        pezzi (risponde 400 al passo `piece`, che non sa nominare): anche un
        file grande scende **intero, a flusso**, dal passo di sempre, e
        `resumable: false` con `note` lo dicono.

        Torna `(risposta, perché_no)` con `arrived` (i byte che di questo file
        sono qui), `resumed_from`, `bytes_moved`, `stored`, `resumable` —
        anche quando c'è un perché no."""
        from . import delivery
        out: Dict[str, Any] = {"arrived": 0, "resumed_from": None, "bytes_moved": 0,
                               "stored": False, "resumable": True}
        where, context, why = _channel(self.name)
        if why:
            return out, why
        piece = piece or PIECE
        slice_size = slice_size or READ_SLICE
        silence = silence or silence_seconds()
        size = int(size)
        if not keeper.claim():
            out["arrived"] = keeper.offset()
            return out, (f"{ref} is being written on this node right now (another delivery "
                         "of the same file): the next round takes it from where it got")
        try:
            if size < piece:
                # [scelta] as for the push: under one piece the file comes whole,
                # one request per photo, and a cut costs at most one piece
                out["resumable"] = False
                return self._take_whole(where, context, out, room_id=room_id, ref=ref,
                                        size=size, keeper=keeper, slice_size=slice_size,
                                        silence=silence, old_peer=False)
            offset = keeper.offset()
            out["arrived"] = offset
            if offset:
                out["resumed_from"] = offset
                keeper.resume()
            else:
                keeper.begin()
            while offset < size:
                end = min(size, offset + piece)
                envelope = transfer.sealed(delivery.PULL, self.sender, step="piece",
                                           room=room_id, ref=ref, size=size, offset=offset,
                                           length=end - offset)
                body = json.dumps(envelope, ensure_ascii=False).encode("utf-8")
                try:
                    code, _h, raw, got, why = _stream_answer(
                        where, "/v1/sync/pull", context, {"Content-Type": "application/json"},
                        body, _guarded(keeper.write), silence=silence, slice_size=slice_size)
                except _WriteFailed as exc:
                    out["arrived"] = keeper.offset()
                    return out, f"{ref} could not be written on this node: {exc.why}"
                out["bytes_moved"] += got
                if code == 400 and "pull step" in _detail(raw) and offset == out["arrived"] \
                        and not out["bytes_moved"]:
                    # a peer older than the pieces: nothing was written, the
                    # file comes whole from the step of always
                    out["resumable"] = False
                    out["resumed_from"] = None
                    return self._take_whole(where, context, out, room_id=room_id, ref=ref,
                                            size=size, keeper=keeper, slice_size=slice_size,
                                            silence=silence, old_peer=True)
                now = keeper.offset()
                out["arrived"] = now
                if why:
                    if got:
                        why = (f"the line dropped during the piece from byte {offset} of {ref} "
                               f"({got} of {end - offset} bytes came): {why}. This node keeps "
                               f"{now} bytes; the next round resumes from there.")
                    return out, why
                if code != 200:
                    detail = _detail(raw)
                    return out, f"{where} answered {code}" + (f": {detail}" if detail else "")
                if now != end:
                    return out, (f"{where} gave {got} bytes for the piece from byte {offset} of "
                                 f"{ref}, not {end - offset}: this node keeps {now}; the next "
                                 "round resumes from there")
                offset = now
            why = keeper.finish()
            if why:
                out["arrived"] = keeper.offset()
                return out, why
            out["stored"] = True
            out["arrived"] = size
            return out, ""
        finally:
            keeper.release()

    def _take_whole(self, where: str, context: Any, out: Dict[str, Any], *, room_id: str,
                    ref: str, size: int, keeper: Any, slice_size: int, silence: int,
                    old_peer: bool) -> Tuple[Dict[str, Any], str]:
        """Il passo di sempre (`step: bytes`), ma a flusso verso il disco: per un
        file più piccolo di un pezzo, e da un pari che non conosce i pezzi.
        Da zero ogni volta: un pari vecchio non sa ripartire da un offset."""
        from . import delivery
        envelope = transfer.sealed(delivery.PULL, self.sender, step="bytes", room=room_id,
                                   ref=ref)
        body = json.dumps(envelope, ensure_ascii=False).encode("utf-8")
        old = OLD_PULL.format(where=where) if old_peer else ""
        keeper.begin()
        try:
            code, _h, raw, got, why = _stream_answer(
                where, "/v1/sync/pull", context, {"Content-Type": "application/json"}, body,
                _guarded(keeper.write), silence=silence, slice_size=slice_size)
        except _WriteFailed as exc:
            return out, f"{ref} could not be written on this node: {exc.why}"
        out["bytes_moved"] += got
        if not why and code != 200:
            detail = _detail(raw)
            why = f"{where} answered {code}" + (f": {detail}" if detail else "")
        if not why and got != size:
            why = f"{where} gave {got} bytes of {ref}, not {size}"
        if not why:
            why = keeper.finish()
            if not why:
                out["stored"] = True
        out["arrived"] = size if out["stored"] else 0
        if old:
            out["note"] = old
        if why:
            return out, f"{why}. {old}" if old else why
        return out, ""

    def send_stamps(self, records: List[Dict[str, Any]], words: Dict[str, Any],
                    room_id: str) -> Tuple[Dict[str, Any], str]:
        from . import delivery
        return self._json("/v1/sync/corpus", delivery.CORPUS, 120,
                          stamps=records, words=words, room=room_id)


class _WriteFailed(Exception):
    """Il disco di questo nodo ha smesso di prendere byte a metà di un ritiro."""

    def __init__(self, why: str):
        super().__init__(why)
        self.why = why


def _guarded(write: Any) -> Any:
    """`write`, con un errore del disco reso riconoscibile: non è il pari che
    non ha risposto, è questo nodo che non ha scritto."""
    def inner(data: bytes) -> None:
        try:
            write(data)
        except OSError as exc:
            raise _WriteFailed(str(exc)) from None
    return inner


class _Unreadable(Exception):
    """La casa dei byte ha smesso di dare byte a metà di un pezzo."""

    def __init__(self, at: int):
        super().__init__(at)
        self.at = at


def describe() -> Dict[str, Any]:
    peers = all()
    return {"peers": len(peers),
            "kept": "memory" if _path() is None else str(_path()),
            "names": sorted(peers)}
