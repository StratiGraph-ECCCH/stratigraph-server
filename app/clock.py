"""L'OROLOGIO DEL CAMPO — un sistema di riferimento dichiarato, non una verità.

════════════════════════════════════════════════════════════════════════════════
## DA DOVE NASCE (E.D., 28 dic 2026)

Sul campo l'orologio del nodo resta quello che era: senza internet nessuno lo
aggiorna, e un Raspberry Pi senza batteria tampone riparte all'ora dell'ultimo
spegnimento. La finestra di sincronizzazione (`delivery.in_window`) leggeva
quell'ora e la dava per buona. L'indicazione di E.D.: «se il server sa in che
orario sta, e manda e registra quell'orario, poi si riesce a riconciliare come
si riconcilia un sistema cartografico».

Allora il tempo si tratta come un sistema di riferimento: si DICHIARA di quale
orologio è un'ora e di quanto quell'orologio era fuori l'ultima volta che si è
potuto misurare, e si riproietta dopo. Il registro delle operazioni fa già
metà di questo (`app/oplog.py`: il `ts` di chi scrive, l'`at` di chi riceve);
questo modulo fa l'altra metà — la dichiarazione del frame.

════════════════════════════════════════════════════════════════════════════════
## COME SI MISURA

Nessun demone e nessun NTP: la misura nasce dalle conversazioni che già
avvengono. Ogni domanda firmata a un pari (`POST /v1/sync/ask`: la bussata, e
la prima domanda di ogni giro) torna con l'ora del pari — il campo `now` della
risposta, al millesimo, da questa versione; e da qualunque versione
l'intestazione HTTP `Date`, al secondo, che uvicorn mette in ogni risposta
(misurato il 28 dic sulla pila di sviluppo, anche su un 403). Lo scarto è

    scarto = ora_mia_a_metà_viaggio − ora_del_pari

positivo quando questo nodo è AVANTI. L'incertezza è mezzo viaggio (il pari
ha letto il suo orologio in un momento qualunque fra andata e ritorno), più
mezzo secondo quando l'ora viene da `Date`, che tronca al secondo.

**Il nodo misura e dichiara, non aggiusta.** L'orologio di sistema non si
tocca mai: questo modulo non scrive l'ora di nessuno, scrive quanto era fuori.

════════════════════════════════════════════════════════════════════════════════
## QUANDO UNA MISURA NON VALE PIÙ

* **La macchina è ripartita** dopo la misura (`/proc/sys/kernel/random/boot_id`
  è cambiato): il Pi senza batteria tampone riparte con un'ora qualunque, e la
  misura di prima non dice niente della nuova. Non si sa più, finché i due non
  si riparlano.
* **L'orologio è stato spostato** senza ripartire (qualcuno ha messo l'ora a
  mano, o un NTP è tornato raggiungibile): lo si vede perché l'ora di sistema
  non avanza più insieme al contatore dall'accensione (`CLOCK_BOOTTIME`, che
  nessuno sposta). Questo si RIPROIETTA, come si riproietta una carta: lo
  scarto di prima meno lo spostamento, e lo si dice.
* **Il tempo passa**: un quarzo senza correzione deriva di qualche secondo al
  giorno. [scelta] L'incertezza cresce di 5 secondi per giorno dalla misura
  (circa 60 parti per milione, più del quarzo di un Pi), e si dichiara.

Dove queste cose non si possono sapere (un Mac, che non ha `boot_id` né
`CLOCK_BOOTTIME`), resta l'età: la si dice, e non si inventa il resto.

════════════════════════════════════════════════════════════════════════════════
## QUANDO L'OROLOGIO È TROPPO INCERTO PER LA FINESTRA

[scelta] **Dieci minuti**, scarto più incertezza. La finestra si scrive in ore
e minuti e il giro cade ogni `every` secondi (cinque minuti di difetto): sotto
i dieci minuti l'errore sposta al più il giro di uno o due battiti, dentro una
finestra che dura ore. Il quarzo che deriva ci arriva in mesi; un Pi ripartito
senza rete è fuori di ore o di giorni. La soglia separa un orologio che deriva
da un orologio sbagliato. Oltre, o senza misura, la finestra cede e il giro
manda (vedi `delivery.mode_at`): mandare su una linea buona quando non si
doveva costa poco, non mandare mai credendo di star mandando costa la campagna.

════════════════════════════════════════════════════════════════════════════════
## DOVE VIVE

Accanto ai pari (`<registro>/clock.json`), perché «misurato ieri alle 18» deve
sopravvivere a un riavvio del processo; in memoria su un nodo senza casa su
disco. Tre sezioni: `measured` (quello che QUESTO nodo ha misurato chiedendo),
`heard` (l'ora che un pari ha scritto nella sua busta quando ha chiesto a noi:
la sua dichiarazione, con il viaggio dentro e quindi solo indicativa) e
`rounds` (il primo giro vero con ciascun pari: la pagina del campo offre la
finestra solo dopo).
"""

from __future__ import annotations

import datetime as _dt
import email.utils
import json
import pathlib
import threading
import time
from typing import Any, Dict, Optional

#: [scelta] oltre questo, scarto più incertezza, la finestra cede (vedi sopra)
UNRELIABLE_SECONDS = 600.0
#: [scelta] quanto cresce l'incertezza per giorno dalla misura (deriva del quarzo)
DRIFT_PER_DAY = 5.0
#: uno spostamento dell'ora di sistema più piccolo di questo non si conta:
#: un NTP che rallenta o accelera l'orologio lo fa di frazioni di secondo
STEP_TOLERANCE = 2.0
#: sotto questo lo scarto si dice «in pari»
IN_STEP_SECONDS = 2.0

_lock = threading.Lock()
_MEMORY: Dict[str, Any] = {}

UTC = _dt.timezone.utc


def _path() -> Optional[pathlib.Path]:
    from . import transfer
    root = transfer._root()
    return (root / "clock.json") if root is not None else None


def _read() -> Dict[str, Any]:
    path = _path()
    if path is None:
        data = _MEMORY
    elif not path.is_file():
        data = {}
    else:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
    return {k: dict(data.get(k) or {}) for k in ("measured", "heard", "rounds")}


def _write(data: Dict[str, Any]) -> None:
    path = _path()
    if path is None:
        _MEMORY.clear()
        _MEMORY.update(data)
        return
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    tmp.replace(path)


# ── la macchina sotto il nodo ────────────────────────────────────────────────

def boot_id() -> Optional[str]:
    """Chi è questa accensione della macchina (Linux; in un contenitore è
    quella dell'ospite, che è la stessa macchina). None dove non si sa."""
    try:
        return pathlib.Path("/proc/sys/kernel/random/boot_id").read_text().strip() or None
    except OSError:
        return None


def anchor() -> Optional[float]:
    """L'ora di sistema meno il contatore dall'accensione: costante finché
    nessuno sposta l'orologio. None dove il contatore non c'è (macOS: il suo
    `monotonic` si ferma quando il Mac dorme, e scambierebbe un sonno per uno
    spostamento — meglio non sapere che sbagliare)."""
    which = getattr(time, "CLOCK_BOOTTIME", None)
    if which is None:
        return None
    try:
        return time.time() - time.clock_gettime(which)
    except OSError:
        return None


def _iso(moment: _dt.datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _parse(text: Any) -> Optional[_dt.datetime]:
    if not text or not isinstance(text, str):
        return None
    try:
        moment = _dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def now_iso() -> str:
    """L'ora di questo nodo, al millesimo, per la risposta a una domanda."""
    return _dt.datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def peer_time(answer: Any, date_header: str = "") -> Optional[tuple]:
    """`(ora_del_pari, mezzo_secondo_di_troncamento)` dalla risposta di un pari:
    il campo `now` se c'è, altrimenti l'intestazione `Date`. None se nessuna
    delle due si legge."""
    if isinstance(answer, dict):
        said = _parse(answer.get("now"))
        if said is not None:
            return said, 0.0
    if date_header:
        try:
            said = email.utils.parsedate_to_datetime(date_header)
        except (TypeError, ValueError):
            said = None
        if said is not None:
            said = said if said.tzinfo else said.replace(tzinfo=UTC)
            # `Date` tronca al secondo: l'ora vera sta in [D, D+1)
            return said + _dt.timedelta(milliseconds=500), 0.5
    return None


# ── misurare ─────────────────────────────────────────────────────────────────

def observe(peer: str, *, sent: float, received: float, answer: Any = None,
            date_header: str = "", how: str = "round") -> Optional[Dict[str, Any]]:
    """Una misura dello scarto, da una domanda che è andata e tornata.

    `sent` e `received` sono `time.time()` di questo nodo prima e dopo il
    viaggio. Torna la misura scritta, o None quando la risposta non diceva
    l'ora (allora non si scrive niente: non si inventa)."""
    told = peer_time(answer, date_header)
    if not peer or told is None or received < sent:
        return None
    said, truncation = told
    middle = (sent + received) / 2.0
    offset = middle - said.timestamp()
    entry = {"offset_seconds": round(offset, 3),
             "uncertainty_seconds": round((received - sent) / 2.0 + truncation, 3),
             "measured_at": _iso(_dt.datetime.fromtimestamp(middle, UTC)),
             "peer_said": _iso(said), "how": how,
             "source": "now" if truncation == 0.0 else "date",
             "boot_id": boot_id(), "anchor": anchor()}
    with _lock:
        data = _read()
        data["measured"][peer] = entry
        _write(data)
    return entry


def heard(peer: str, made_at: Any, *, received: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """L'ora che un pari ha scritto nella sua busta (`made_at`) quando ha
    chiesto a questo nodo: la SUA dichiarazione. Il viaggio ci sta dentro e
    non si conosce, quindi lo scarto è indicativo (per eccesso di un viaggio
    di sola andata), e lo si dice. Serve a chi riceve per sapere di quale
    orologio sono le ore che arrivano da quel campo."""
    said = _parse(made_at)
    if not peer or said is None:
        return None
    received = time.time() if received is None else received
    entry = {"offset_seconds": round(said.timestamp() - received, 3),
             "heard_at": _iso(_dt.datetime.fromtimestamp(received, UTC)),
             "peer_said": _iso(said), "source": "envelope"}
    with _lock:
        data = _read()
        before = data["heard"].get(peer) or {}
        # una busta al secondo, scritta una volta al minuto: la domanda dei file
        # arriva a pagine, e riscrivere il file per ognuna non dice niente di più
        last = _parse(before.get("heard_at"))
        if last is not None and abs(received - last.timestamp()) < 60:
            return before
        data["heard"][peer] = entry
        _write(data)
    return entry


def round_seen(peer: str, at: Optional[str] = None) -> str:
    """Il primo giro vero con questo pari (il pari ha risposto): si scrive una
    volta, e da allora la pagina del campo offre la finestra."""
    with _lock:
        data = _read()
        first = data["rounds"].get(peer)
        if first:
            return str(first)
        first = at or _iso(_dt.datetime.now(UTC))
        data["rounds"][peer] = first
        _write(data)
        return first


def rounds() -> Dict[str, str]:
    return {k: str(v) for k, v in _read()["rounds"].items()}


def forget_all() -> None:
    """Per le prove."""
    with _lock:
        _write({"measured": {}, "heard": {}, "rounds": {}})


# ── dichiarare ───────────────────────────────────────────────────────────────

def _still(entry: Dict[str, Any], now: float) -> Dict[str, Any]:
    """Quello che resta vero di una misura adesso: valida o no (e perché),
    lo scarto riproiettato e l'incertezza cresciuta con l'età."""
    measured = _parse(entry.get("measured_at"))
    if measured is None:
        return {"valid": False, "why": "the measurement does not read"}
    then_boot, then_anchor = entry.get("boot_id"), entry.get("anchor")
    boot = boot_id()
    if then_boot and boot and then_boot != boot:
        return {"valid": False, "why": (
            "this machine has been restarted since the last measurement, and a machine that "
            "restarts without a network may wake up at any hour: not known again until it "
            "talks to the other node")}
    offset = float(entry.get("offset_seconds") or 0.0)
    moved = 0.0
    here = anchor()
    if then_anchor is not None and here is not None:
        moved = here - float(then_anchor)
        if abs(moved) < STEP_TOLERANCE:
            moved = 0.0
    # l'età si conta col contatore che nessuno sposta, quando c'è: un orologio
    # spostato di un giorno non deve far sembrare la misura vecchia di un giorno
    age = max(0.0, now - moved - measured.timestamp())
    return {"valid": True, "offset": offset + moved, "moved": moved, "age": age,
            "uncertainty": float(entry.get("uncertainty_seconds") or 0.0)
                           + DRIFT_PER_DAY * age / 86400.0}


def amount(seconds: float, lang: str = "en") -> str:
    """Una durata in parole: secondi, minuti, ore o giorni."""
    s = abs(seconds)
    it = lang == "it"
    if s < 90:
        n, one, many = round(s), ("secondo" if it else "second"), ("secondi" if it else "seconds")
    elif s < 90 * 60:
        n, one, many = round(s / 60), ("minuto" if it else "minute"), ("minuti" if it else "minutes")
    elif s < 48 * 3600:
        n, one, many = round(s / 3600), ("ora" if it else "hour"), ("ore" if it else "hours")
    else:
        n, one, many = round(s / 86400), ("giorno" if it else "day"), ("giorni" if it else "days")
    return f"{n} {one if n == 1 else many}"


def declare(*, node: str = "", tz: str = "", now: Optional[float] = None) -> Dict[str, Any]:
    """Il sistema di riferimento di questo nodo, detto per intero.

    Di quale nodo è l'orologio, in che fuso si dichiara, di quanto era fuori
    rispetto a quale pari l'ultima volta che si è potuto misurare, e quando —
    oppure che non lo si sa. `reliable` dice se basta per la finestra."""
    now = time.time() if now is None else now
    data = _read()
    out: Dict[str, Any] = {
        "node": node, "now": _iso(_dt.datetime.fromtimestamp(now, UTC)), "tz": tz,
        "known": False, "against": "", "offset_seconds": None, "uncertainty_seconds": None,
        "measured_at": "", "how": "", "source": "", "age_seconds": None, "moved_seconds": 0.0,
        "reliable": False, "limit_seconds": UNRELIABLE_SECONDS, "words": "", "why": "",
        "heard": {k: dict(v) for k, v in sorted(data["heard"].items())}}
    best = None
    stale = ""
    for peer, entry in data["measured"].items():
        got = _still(entry, now)
        if not got["valid"]:
            stale = stale or got["why"]
            continue
        if best is None or str(entry.get("measured_at")) > str(best[1].get("measured_at")):
            best = (peer, entry, got)
    if best is None:
        out["why"] = stale or ("this node has never been able to measure its clock: it has not "
                               "talked to another node yet")
        out["words"] = ("The clock of this node has not been compared with another node's: "
                        "how far off it is, is not known. " + (stale and f"({stale})" or ""))
        out["words"] = out["words"].strip()
        return out
    peer, entry, got = best
    offset, unc = got["offset"], got["uncertainty"]
    out.update({"known": True, "against": peer, "offset_seconds": round(offset, 3),
                "uncertainty_seconds": round(unc, 3), "measured_at": entry.get("measured_at", ""),
                "how": entry.get("how", ""), "source": entry.get("source", ""),
                "age_seconds": round(got["age"]), "moved_seconds": round(got["moved"], 3)})
    out["reliable"] = abs(offset) + unc <= UNRELIABLE_SECONDS
    if abs(offset) <= max(IN_STEP_SECONDS, unc):
        side = f"is in step with «{peer}» (within {amount(max(unc, 1.0))})"
    else:
        side = (f"is {amount(offset)} {'ahead of' if offset > 0 else 'behind'} «{peer}»")
    words = f"The clock of this node {side}, measured at {out['measured_at']} (this node's clock)."
    if got["moved"]:
        words += (f" Since then this machine's clock was moved by {amount(got['moved'])}: "
                  "the measurement is carried across the move.")
    if not out["reliable"]:
        out["why"] = (f"the clock may be off by {amount(abs(offset) + unc)}, more than "
                      f"{amount(UNRELIABLE_SECONDS)}: the window's hours cannot be trusted")
    out["words"] = words
    return out
