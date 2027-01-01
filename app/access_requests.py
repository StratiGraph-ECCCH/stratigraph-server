"""CHIEDERE L'ACCESSO A UN NODO ISTITUZIONALE (1 gen 2027, MICRO-angolo-3,
dallo studio «chi sono e dove lavoro»; E.D., 1 gen 2027, 12:44: «dinamiche
fondative», dentro lo scope del 21 gennaio).

Chi entra con ORCID e manca dal registro del nodo legge «ORCID ti ha
riconosciuto; per questo nodo serve l'iscrizione» e può lasciare UNA
richiesta: l'iD e il nome che ORCID ha dato, due righe sue, la data. Il gestore
la trova in Persone, in cima, e la accoglie scegliendo il profilo, oppure la
chiude con una riga facoltativa. Le stanze restano una decisione a parte: chi è
accolto è iscritto al nodo e non ha ancora nessuna stanza.

## Le regole, tutte qui

* **Mai una richiesta anonima.** La chiede solo chi porta un gettone del nodo
  ottenuto con ORCID in questo accesso (`auth_mode == "orcid"`): l'iD e il nome
  sono quelli che ORCID ha verificato, non quelli che la persona scrive.
* **Una per persona e per nodo.** Una in attesa blocca la seconda; una ritirata
  o accolta lascia chiederne un'altra; una chiusa dal gestore resta finché il
  nodo la cancella (30 giorni), poi se ne può fare un'altra.
* **Un tetto** alle richieste in attesa sul nodo (`OPEN_MAX`): oltre, il nodo
  risponde 429 e lo dice.
* **Solo istituzionali**, e solo se il gestore la accende (spenta di
  fabbrica: il nodo raccoglie dati personali quando chi lo gestisce lo ha
  deciso). La carta pubblica dice se il nodo le riceve (`card`).
* **Dati personali.** Le legge chi gestisce il nodo (gli operatori). Una
  richiesta in attesa si cancella dopo `KEEP_PENDING_DAYS` giorni; accolta,
  chiusa o ritirata dopo `KEEP_DONE_DAYS`. La pulizia la fa ogni lettura e ogni
  scrittura: nessun lavoro di fondo. Ogni atto va nel registro degli eventi del
  nodo (`people.log_event`) con l'iD, la data e l'esito, MAI il testo né la
  riga di chi chiude.

Il file sta accanto al registro delle persone (`access-requests.json`), come
`node-card.json`; senza una cartella, in memoria.
"""

from __future__ import annotations

import datetime
import json
import os
import pathlib
import re
import threading
from typing import Any, Dict, List, Optional, Tuple

from . import transfer

#: due righe di testo, non una lettera
TEXT_MAX = 500
#: la riga facoltativa di chi chiude
NOTE_MAX = 200
#: quante richieste in attesa tiene un nodo, al massimo
OPEN_MAX = 50
#: quanto si tiene una richiesta in attesa, e una che ha avuto un esito
KEEP_PENDING_DAYS = 90
KEEP_DONE_DAYS = 30

STATES = ("pending", "accepted", "closed", "withdrawn")
#: le parole degli stati, per chi legge
STATE_WORDS = {
    "pending": ("in attesa", "waiting"),
    "accepted": ("accolta", "accepted"),
    "closed": ("chiusa", "closed"),
    "withdrawn": ("ritirata", "withdrawn"),
}

_lock = threading.Lock()
_MEMORY: Dict[str, Any] = {}


class RequestRefused(Exception):
    """Un no con la sua ragione, il suo codice HTTP e le frasi in it e en."""

    def __init__(self, status: int, reason: str, it: str, en: str):
        super().__init__(en)
        self.status, self.reason, self.it, self.en = status, reason, it, en

    def body(self) -> Dict[str, Any]:
        return {"detail": self.en, "reason": self.reason, "it": self.it, "en": self.en}


# ── il file ──────────────────────────────────────────────────────────────────

def _path() -> Optional[pathlib.Path]:
    root = transfer._root()
    return (root / "access-requests.json") if root is not None else None


def _read() -> Dict[str, Any]:
    path = _path()
    if path is None:
        return json.loads(json.dumps(_MEMORY))
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write(data: Dict[str, Any]) -> None:
    path = _path()
    if path is None:
        _MEMORY.clear()
        _MEMORY.update(json.loads(json.dumps(data)))
        return
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True),
                   encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)      # dati personali: solo il processo del nodo
    except OSError:
        pass
    tmp.replace(path)


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def _iso(when: datetime.datetime) -> str:
    return when.isoformat(timespec="seconds").replace("+00:00", "Z")


def _parse(text: Any) -> Optional[datetime.datetime]:
    try:
        return datetime.datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None


def _log(kind: str, *, by: Optional[str], **fields: Any) -> None:
    from . import people
    people.log_event(kind, by=by, **fields)


# ── la durata ────────────────────────────────────────────────────────────────

def delete_after(entry: Dict[str, Any]) -> str:
    """Il giorno in cui il nodo cancella questa richiesta (ISO, UTC)."""
    if entry.get("state") == "pending":
        start, days = _parse(entry.get("asked_at")), KEEP_PENDING_DAYS
    else:
        start = _parse(entry.get("decided_at") or entry.get("asked_at"))
        days = KEEP_DONE_DAYS
    if start is None:
        return ""
    return _iso(start + datetime.timedelta(days=days))


def _purge(data: Dict[str, Any], now: datetime.datetime) -> List[Dict[str, Any]]:
    """Toglie da `data` le richieste scadute; le restituisce."""
    gone = []
    book = data.get("requests") or {}
    for orcid in list(book):
        until = _parse(delete_after(book[orcid]))
        if until is not None and now >= until:
            gone.append(book.pop(orcid))
    data["requests"] = book
    return gone


def _load(now: Optional[datetime.datetime] = None) -> Dict[str, Any]:
    """Il file, già ripulito; le cancellazioni vanno nel registro degli eventi."""
    data = _read()
    gone = _purge(data, now or _now())
    if gone:
        _write(data)
        for entry in gone:
            _log("access_request.deleted", by=None, orcid=entry.get("orcid"),
                 state=entry.get("state"),
                 kept_days=KEEP_PENDING_DAYS if entry.get("state") == "pending"
                 else KEEP_DONE_DAYS)
    return data


# ── l'interruttore e la carta ────────────────────────────────────────────────

def institutional(environ: Optional[Dict[str, str]] = None) -> bool:
    from . import node_kind
    return node_kind.kind(environ) == "institutional"


def settings() -> Dict[str, Any]:
    raw = _read().get("settings") or {}
    return {"on": bool(raw.get("on")), "set_by": raw.get("set_by"),
            "set_at": str(raw.get("set_at") or "")}


def receives(environ: Optional[Dict[str, str]] = None) -> bool:
    """Il nodo riceve richieste: è istituzionale e il gestore le ha accese."""
    return institutional(environ) and settings()["on"]


def set_on(on: bool, *, by: Optional[str]) -> Dict[str, Any]:
    with _lock:
        data = _read()
        before = bool((data.get("settings") or {}).get("on"))
        data["settings"] = {"on": bool(on), "set_by": by, "set_at": _iso(_now())}
        _write(data)
    if before != bool(on):
        _log("access_requests.switched", by=by, on=bool(on))
    return settings()


def card(environ: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """Il blocco `access_requests` della carta pubblica: se il nodo le riceve,
    e la frase. Nessun numero: quante persone chiedono non è della vetrina."""
    if receives(environ):
        return {"on": True,
                "it": "Questo nodo riceve le richieste d'accesso: chi entra con ORCID "
                      "e manca dall'elenco può chiedere l'iscrizione.",
                "en": "This node receives access requests: whoever signs in with "
                      "ORCID and is not on its list can ask to be enrolled."}
    return {"on": False}


# ── le frasi per chi chiede ──────────────────────────────────────────────────

def privacy() -> Dict[str, str]:
    """Chi la legge e quanto si tiene: la pagina lo dice prima del modulo."""
    return {
        "it": (f"La tua richiesta la leggono le persone che gestiscono questo nodo. "
               f"Il nodo la tiene finché è in attesa, al massimo {KEEP_PENDING_DAYS} "
               f"giorni; accolta, chiusa o ritirata, la cancella dopo {KEEP_DONE_DAYS} "
               "giorni. Nel registro delle azioni dei gestori restano il tuo iD, la "
               "data e l'esito, senza il testo."),
        "en": (f"Your request is read by the people who manage this node. The node "
               f"keeps it while it is waiting, for {KEEP_PENDING_DAYS} days at most; "
               f"once accepted, closed or withdrawn, it deletes it after "
               f"{KEEP_DONE_DAYS} days. The managers' log keeps your iD, the date and "
               "the outcome, without the text."),
    }


def _manager(managed_by: str) -> Tuple[str, str]:
    if managed_by:
        return f"chi gestisce il nodo ({managed_by})", f"whoever manages the node ({managed_by})"
    return "chi gestisce il nodo", "whoever manages the node"


def sentence(state: Optional[str], *, enrolled: bool, on: bool, managed_by: str = "",
             note: str = "") -> Dict[str, str]:
    """La frase per chi ha fatto l'accesso con ORCID, nel suo stato."""
    who_it, who_en = _manager(managed_by)
    if state == "accepted" and enrolled:
        return {"it": "La tua richiesta è accolta: ora fai parte di questo nodo. Le "
                      "stanze te le dà chi le tiene.",
                "en": "Your request is accepted: you are enrolled on this node. Rooms "
                      "are given by whoever keeps them."}
    if enrolled:
        return {"it": "Fai parte di questo nodo.", "en": "You are enrolled on this node."}
    if state == "pending":
        return {"it": f"La tua richiesta è in attesa: la legge {who_it}.",
                "en": f"Your request is waiting: {who_en} reads it."}
    if state == "closed":
        tail_it = f" «{note}»" if note else ""
        tail_en = f" «{note}»" if note else ""
        return {"it": f"La tua richiesta è chiusa.{tail_it} Per parlarne, scrivi a {who_it}.",
                "en": f"Your request is closed.{tail_en} To talk it over, write to {who_en}."}
    head_it = "ORCID ti ha riconosciuto; per questo nodo serve l'iscrizione"
    head_en = "ORCID recognised you; this node needs you to be enrolled"
    if not on:
        return {"it": f"{head_it}: scrivi a {who_it}.",
                "en": f"{head_en}: write to {who_en}."}
    if state == "withdrawn":
        return {"it": f"Hai ritirato la tua richiesta. {head_it}: puoi chiedere di nuovo "
                      "l'accesso quando vuoi.",
                "en": f"You withdrew your request. {head_en}: you can ask for access "
                      "again whenever you like."}
    return {"it": f"{head_it}: chiedi l'accesso, e {who_it} lo legge.",
            "en": f"{head_en}: ask for access, and {who_en} reads it."}


# ── gli atti ─────────────────────────────────────────────────────────────────

def clean_text(text: Any, limit: int = TEXT_MAX, *, required: bool = True) -> str:
    """Il testo, con gli a capo di Windows resi semplici e al massimo due righe
    vuote di fila; `ValueError` se vuoto (quando serve) o troppo lungo."""
    said = str(text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    said = re.sub(r"\n{3,}", "\n\n", said)
    if required and not said:
        raise ValueError("write a line or two: who you are and what you will work on here. "
                         "Nothing was written")
    if len(said) > limit:
        raise ValueError(f"at most {limit} characters (this one has {len(said)}). "
                         "Nothing was written")
    return said


def get(orcid: str) -> Optional[Dict[str, Any]]:
    entry = (_load().get("requests") or {}).get(orcid)
    return dict(entry, delete_after=delete_after(entry)) if entry else None


def listing() -> List[Dict[str, Any]]:
    """Tutte, quelle in attesa per prime (dalla più vecchia), poi le altre
    (dalla più recente)."""
    book = list((_load().get("requests") or {}).values())
    waiting = sorted((r for r in book if r.get("state") == "pending"),
                     key=lambda r: str(r.get("asked_at") or ""))
    others = sorted((r for r in book if r.get("state") != "pending"),
                    key=lambda r: str(r.get("decided_at") or r.get("asked_at") or ""),
                    reverse=True)
    return [dict(r, delete_after=delete_after(r)) for r in waiting + others]


def ask(orcid: str, name: str, text: Any, *, managed_by: str = "") -> Dict[str, Any]:
    """Una richiesta nuova. Chi la chiama ha già controllato che l'iD viene da
    un accesso con ORCID, che il nodo la riceve e che la persona non è iscritta."""
    said = clean_text(text)
    who_it, who_en = _manager(managed_by)
    with _lock:
        data = _load()
        book = data.setdefault("requests", {})
        old = book.get(orcid)
        if old and old.get("state") == "pending":
            raise RequestRefused(
                409, "already_waiting",
                f"Hai già una richiesta in attesa su questo nodo: la legge {who_it}.",
                f"You already have a request waiting on this node: {who_en} reads it.")
        if old and old.get("state") == "closed":
            until = delete_after(old)[:10]
            raise RequestRefused(
                409, "closed_recently",
                f"La tua richiesta è stata chiusa: potrai farne un'altra dal {until}. "
                f"Per parlarne prima, scrivi a {who_it}.",
                f"Your request was closed: you can make another one from {until}. To "
                f"talk it over sooner, write to {who_en}.")
        waiting = sum(1 for r in book.values() if r.get("state") == "pending")
        if waiting >= OPEN_MAX:
            raise RequestRefused(
                429, "full",
                f"Questo nodo ha già {waiting} richieste in attesa: riprova fra qualche "
                f"giorno, oppure scrivi a {who_it}.",
                f"This node already has {waiting} requests waiting: try again in a few "
                f"days, or write to {who_en}.")
        entry = {"orcid": orcid, "name": str(name or "").strip(), "text": said,
                 "asked_at": _iso(_now()), "state": "pending"}
        book[orcid] = entry
        _write(data)
    _log("access_request.asked", by=orcid, orcid=orcid)
    return dict(entry, delete_after=delete_after(entry))


def withdraw(orcid: str) -> Dict[str, Any]:
    with _lock:
        data = _load()
        entry = (data.get("requests") or {}).get(orcid)
        if not entry or entry.get("state") != "pending":
            raise RequestRefused(
                409, "nothing_waiting",
                "Su questo nodo non hai nessuna richiesta in attesa da ritirare.",
                "You have no request waiting on this node to withdraw.")
        entry.update(state="withdrawn", decided_at=_iso(_now()), decided_by=orcid)
        _write(data)
    _log("access_request.withdrawn", by=orcid, orcid=orcid)
    return dict(entry, delete_after=delete_after(entry))


def _decide(orcid: str, state: str, *, by: Optional[str], **fields: Any) -> Dict[str, Any]:
    with _lock:
        data = _load()
        entry = (data.get("requests") or {}).get(orcid)
        if not entry:
            raise RequestRefused(404, "no_request",
                                 "Nessuna richiesta di questo iD su questo nodo.",
                                 "No request from this iD on this node.")
        if entry.get("state") != "pending":
            word_it, word_en = STATE_WORDS.get(entry.get("state"), ("", ""))
            raise RequestRefused(409, "not_waiting",
                                 f"Questa richiesta è già {word_it}.",
                                 f"This request is already {word_en}.")
        entry.update(state=state, decided_at=_iso(_now()), decided_by=by, **fields)
        _write(data)
    return dict(entry, delete_after=delete_after(entry))


def peek_pending(orcid: str) -> Dict[str, Any]:
    """La richiesta in attesa di questo iD, o il no (404, 409)."""
    entry = (_load().get("requests") or {}).get(orcid)
    if not entry:
        raise RequestRefused(404, "no_request",
                             "Nessuna richiesta di questo iD su questo nodo.",
                             "No request from this iD on this node.")
    if entry.get("state") != "pending":
        word_it, word_en = STATE_WORDS.get(entry.get("state"), ("", ""))
        raise RequestRefused(409, "not_waiting", f"Questa richiesta è già {word_it}.",
                             f"This request is already {word_en}.")
    return dict(entry)


def accept(orcid: str, *, by: Optional[str], profile: str) -> Dict[str, Any]:
    done = _decide(orcid, "accepted", by=by, profile=profile)
    _log("access_request.accepted", by=by, orcid=orcid, profile=profile)
    return done


def close(orcid: str, *, by: Optional[str], note: Any = "") -> Dict[str, Any]:
    line = re.sub(r"\s+", " ", clean_text(note, NOTE_MAX, required=False)).strip()
    done = _decide(orcid, "closed", by=by, note=line)
    # la riga resta nella richiesta, che si cancella; nel registro solo l'esito
    _log("access_request.closed", by=by, orcid=orcid)
    return done
