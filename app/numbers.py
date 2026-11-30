"""La prenotazione del numero (30 nov 2026).

Decisione di E.D.: il nodo da campo dà **il prossimo numero libero** di
un'unità, e la prenotazione è essenziale — due persone che chiedono un numero
nello stesso momento, da due telefoni, non devono riceverne uno uguale. Il
numero lo **chiede** una persona, il nodo lo **propone e lo tiene da parte**, e
diventa il nome di un'unità solo quando chi scava lo conferma: qui non nasce
nessuna unità e non si scrive nessun nome (regola del 12 novembre, i numeri non
si assegnano in silenzio).

UN VERBO, `number`, con tre azioni:

* ``next`` — il prossimo libero per questo tipo in quest'area: si guardano i
  numeri delle unità della stanza **e** le prenotazioni vive, si prende il
  successivo del più alto, lo si prenota e lo si dice con la sua scadenza;
* ``take`` — un numero detto dalla persona: libero → suo; già di un'unità o
  prenotato da un altro → si risponde con chi lo tiene o quale unità lo usa;
* ``release`` — chi lo tiene, oppure con ``force`` chi amministra la stanza.

**Il prossimo dopo il più alto, non il primo buco** (decisione di E.D.): i
buchi di solito sono voluti — numeri dati sulla carta, unità annullate, serie
riservate — e riusarli è il modo più rapido per avere due cose con lo stesso
nome in due taccuini diversi.

## Due differenze dalle prese dei `.blend` (`app/holds.py`)

**Durevole, non in RAM.** Una presa di un `.blend` vive in memoria e un riavvio
la libera, perché Blender la rinnova ogni minuto. Un numero prenotato è già
stato scritto su un sacchetto o detto a un collega: un riavvio non lo può
regalare a un altro. Quindi le prenotazioni stanno in uno store come le ACL e
gli inviti, e la scadenza si misura sull'orologio del muro — l'orologio
monotòno riparte da zero al riavvio, e con quello una prenotazione di ieri
sembrerebbe nata adesso.

**Scadenza lunga.** Un numero si chiede la mattina e si usa nel pomeriggio, a
volte il giorno dopo: :data:`TTL_SECONDS` è 24 ore, senza rinnovo. Scaduta,
torna libero.

**Si consuma da sé.** Quando nella stanza nasce un'unità con quel numero (per
quel tipo e in quell'area), la prenotazione sparisce alla prima lettura: ha
fatto il suo mestiere, e tenerla sarebbe dire che un numero è occupato due
volte.

## La regola che legge il numero da un nome

La testa (`US 12`, `USM-3`) la legge s3Dgraphy (`number_of_name`), che è dove
quella regola vive per tutti. **E dal 30 novembre 2026, con la dev150, ci
vivono anche le altre tre**: il nome composto dell'importer (`1.US2`,
`1.1.USM12`, dove davanti c'è il luogo), l'area di un'unità e la chiave «tipo +
numero + area». Erano scritte due volte, qui e in StratiField, ed era la terza
volta che qualcuno le riallineava a mano.

Quello che resta qui sono tre righe di delega e un ripiego: la libreria si
chiede, e se un nodo monta una s3Dgraphy più vecchia della dev150 la copia
locale risponde al posto suo. Il ripiego si toglie il giorno in cui nessun
nodo monta più una s3Dgraphy di prima — non prima, perché un nodo da campo si
aggiorna quando torna in rete.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import threading
import time
from typing import Any, Dict, Iterable, List, Optional, Protocol, Tuple

#: 24 ore: un numero si chiede la mattina e si usa nel pomeriggio (E.D.)
TTL_SECONDS = 24 * 60 * 60
ACTIONS = ("next", "take", "release")
#: un tipo è un'etichetta corta (US, USM, F, P, S…): il server conta etichette
#: e non decide che cosa siano, così il verbo serve ai reperti e ai campioni
#: quando il datamodel li avrà, senza cambiare una riga
KIND_MAX = 16
AREA_MAX = 64
#: il numero più alto che si può prenotare: un numero è un numero di scavo, non
#: un identificativo
NUMBER_MAX = 10 ** 9


class NumberError(ValueError):
    """Una richiesta che non si può nemmeno valutare (azione, tipo, numero)."""


# ── la regola che legge il numero da un nome ─────────────────────────────────

def _head(name: Any) -> Tuple[str, str]:
    """`(codice, numero)` di un nome che comincia con codice e numero — la
    regola di s3Dgraphy, non una sua copia."""
    try:
        from s3dgraphy.importer.unit_numbers import number_of_name
    except ImportError:  # una s3Dgraphy più vecchia: si dice, non si indovina
        return "", ""
    verdict = number_of_name(str(name or "").split(" — ")[0].strip()) or {}
    if verdict.get("status") != "numbered":
        return "", ""
    return str(verdict.get("code") or ""), str(verdict.get("number") or "")


#: LA LIBRERIA PRIMA, LA COPIA DOPO (30 nov 2026). Dalla dev150 le tre regole
#: stanno in s3Dgraphy, dove devono stare; qui resta la delega e un ripiego per
#: un nodo che monta una s3Dgraphy più vecchia. Il ripiego è il codice di
#: prima, parola per parola: due risposte diverse sarebbero peggio di una copia.
try:                                   # pragma: no cover - dipende dal pacchetto
    from s3dgraphy import (area_of_unit as _area_of_unit,
                           name_number as _name_number,
                           unit_key as _unit_key)
except ImportError:                    # pragma: no cover
    _area_of_unit = _name_number = _unit_key = None


def name_number(name: Any) -> Tuple[str, str, str]:
    """`(codice, numero, prefisso)` dal nome composto dell'importer: `1.US2` →
    `("US", "2", "1")`, `1.1.USM12` → `("USM", "12", "1.1")`. Un nome senza
    prefisso non è un nome dell'importer, e `("", "", "")` vuol dire che il
    nome non dice un'unità numerata: non si indovina."""
    if _name_number is not None:
        return _name_number(name)
    text = str(name if name is not None else "").strip()
    if "." not in text:
        return "", "", ""
    prefix = text.rsplit(".", 1)[0].strip()
    code, number = _head(text)
    if not prefix or not number:
        return "", "", ""
    return code, number, prefix


def area_of_unit(node: Dict[str, Any], nodes: Dict[str, Dict[str, Any]],
                 edges: Iterable[Dict[str, Any]]) -> str:
    """L'area di un'unità: il luogo di livello `area` in cui sta
    (`is_in_location` verso un gruppo di luoghi con `data.level = "area"`), e
    in mancanza il primo componente del prefisso del nome composto
    (`1.1.US1` → `1`). `""` quando l'unità non dice in che area sta."""
    if _area_of_unit is not None:
        return _area_of_unit(node, nodes, edges)
    nid = str((node or {}).get("id") or "")
    for e in edges or ():
        if e.get("edge_type") != "is_in_location" or str(e.get("source")) != nid:
            continue
        place = nodes.get(str(e.get("target"))) or {}
        data = place.get("data") if isinstance(place.get("data"), dict) else {}
        if str(data.get("level") or "") == "area" and str(place.get("name") or "").strip():
            return str(place["name"]).strip()
    prefix = name_number((node or {}).get("name"))[2]
    return prefix.split(".")[0].strip() if prefix else ""


def unit_key(node: Dict[str, Any], area: str = "") -> Tuple[str, str, str]:
    """La chiave di un'unità: `(tipo, numero, area)`. Due unità sono in
    conflitto quando hanno la stessa chiave — `1.US2` e `2.US2` non lo sono.
    `("", "", "")` per un'unità senza numero."""
    if _unit_key is not None:
        return _unit_key(node, area)
    code, number, _prefix = name_number((node or {}).get("name"))
    if not number:
        code, number = _head((node or {}).get("name"))
    return (code, number, area) if number else ("", "", "")


def used_numbers(document: Dict[str, Any], kind: str, area: str) -> Dict[int, str]:
    """`{numero: come si chiama l'unità}` già usati in questa stanza per questo
    tipo in quest'area. Legge tutti i grafi dello studio: un numero dato in un
    grafo e riusato in un altro sarebbe comunque due cose con lo stesso nome
    sullo stesso scavo."""
    out: Dict[int, str] = {}
    graphs = (document or {}).get("graphs") or {}
    for section in graphs.values():
        if not isinstance(section, dict):
            continue
        nodes = {str(n.get("id")): n for n in section.get("nodes") or []
                 if isinstance(n, dict)}
        edges = section.get("edges") or []
        for node in nodes.values():
            its_area = area_of_unit(node, nodes, edges)
            code, number, _ = unit_key(node, its_area)
            if not number or code.upper() != str(kind).upper():
                continue
            if str(its_area or "") != str(area or ""):
                continue
            try:
                out.setdefault(int(number), str(node.get("name") or node.get("id") or ""))
            except ValueError:
                continue
    return out


# ── lo store, come quello degli inviti e delle ACL ───────────────────────────

class NumbersStore(Protocol):
    """Le prenotazioni di una stanza, come `{chiave: record}`."""

    def get(self, room_id: str) -> Optional[Dict[str, Any]]: ...

    def put(self, room_id: str, records: Dict[str, Any]) -> None: ...

    def ids(self) -> List[str]: ...


class InMemoryNumbersStore:
    """Prove e portatile. Muore col processo — e con lui le prenotazioni, che
    è il motivo per cui su un nodo vero si configura una directory."""

    def __init__(self) -> None:
        self._data: Dict[str, str] = {}
        self._lock = threading.Lock()

    def get(self, room_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            raw = self._data.get(room_id)
        return json.loads(raw) if raw is not None else None

    def put(self, room_id: str, records: Dict[str, Any]) -> None:
        blob = json.dumps(records, sort_keys=True, ensure_ascii=False)
        with self._lock:
            self._data[room_id] = blob

    def ids(self) -> List[str]:
        with self._lock:
            return sorted(self._data)

    def delete(self, room_id: str) -> bool:
        with self._lock:
            return self._data.pop(room_id, None) is not None


class DirectoryNumbersStore:
    """Una directory di `<stanza>.numbers.json`, scritta atomicamente, accanto
    alle ACL: è lì che sta la verità durevole che non è lo studio."""

    def __init__(self, root: str) -> None:
        self.root = pathlib.Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, room_id: str) -> pathlib.Path:
        safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in room_id)
        return self.root / f"{safe}.numbers.json"

    def get(self, room_id: str) -> Optional[Dict[str, Any]]:
        path = self._path(room_id)
        if not path.is_file():
            return None
        return json.loads(path.read_text(encoding="utf-8"))

    def put(self, room_id: str, records: Dict[str, Any]) -> None:
        path = self._path(room_id)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(records, ensure_ascii=False, indent=1,
                                  sort_keys=True), encoding="utf-8")
        tmp.replace(path)

    def delete(self, room_id: str) -> bool:
        path = self._path(room_id)
        existed = path.is_file()
        path.unlink(missing_ok=True)
        return existed

    def ids(self) -> List[str]:
        return sorted(p.name[: -len(".numbers.json")]
                      for p in self.root.glob("*.numbers.json"))


def numbers_store_from_env(environ: Optional[Dict[str, str]] = None) -> NumbersStore:
    env = environ if environ is not None else os.environ
    directory = (env.get("EM_NUMBERS_DIR") or env.get("EM_ACL_DIR")
                 or env.get("EM_SNAPSHOT_DIR"))
    if directory:
        return DirectoryNumbersStore(directory)
    return InMemoryNumbersStore()


def describe(store: NumbersStore) -> str:
    return {
        "InMemoryNumbersStore": "memory (not durable — reservations die with the process)",
        "DirectoryNumbersStore": "directory (beside the ACLs)",
    }.get(type(store).__name__, type(store).__name__)


# ── le prenotazioni ──────────────────────────────────────────────────────────

def check_kind(kind: Any) -> str:
    text = str(kind or "").strip()
    if not text:
        raise NumberError("a reservation needs a `kind`: the unit's code (US, USM…)")
    if len(text) > KIND_MAX or not re.match(r"^[\w.\-]+$", text, re.UNICODE):
        raise NumberError(f"a `kind` is a short label of at most {KIND_MAX} "
                          f"characters (letters, digits, - and .)")
    return text.upper()


def check_area(area: Any) -> str:
    text = str(area or "").strip()
    if len(text) > AREA_MAX:
        raise NumberError(f"an `area` is at most {AREA_MAX} characters")
    return text


def check_number(number: Any) -> int:
    try:
        value = int(str(number).strip())
    except (TypeError, ValueError):
        raise NumberError(f"a number is a whole number, not {number!r}") from None
    if value < 0 or value > NUMBER_MAX:
        raise NumberError(f"a number is between 0 and {NUMBER_MAX}")
    return value


def key_of(kind: str, area: str, number: int) -> str:
    return f"{kind}/{area}/{number}"


class Numbers:
    """Le prenotazioni di tutte le stanze, sopra uno store durevole.

    Un lucchetto per stanza serializza leggi-decidi-scrivi: due `next`
    contemporanei sulla stessa stanza danno due numeri diversi. Il limite
    dichiarato è lo stesso del corpus: fra due processi (due repliche) resta la
    finestra fra la lettura e la scrittura, che si chiude solo con una scrittura
    condizionale dello store.
    """

    def __init__(self, store: NumbersStore, wall=time.time) -> None:
        self.store = store
        self._wall = wall
        self._locks: Dict[str, threading.Lock] = {}
        self._guard = threading.Lock()

    def _lock_for(self, room_id: str) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(room_id, threading.Lock())

    def _read(self, room_id: str) -> Dict[str, Any]:
        got = self.store.get(room_id)
        return dict(got) if isinstance(got, dict) else {}

    def _live(self, records: Dict[str, Any], document: Optional[Dict[str, Any]]
              ) -> Tuple[Dict[str, Any], bool]:
        """Le prenotazioni ancora in piedi, e se qualcosa è caduto: scadute e
        consumate si tolgono qui, alla lettura, come la scadenza delle prese."""
        now = float(self._wall())
        kept: Dict[str, Any] = {}
        changed = False
        born: Dict[Tuple[str, str], Dict[int, str]] = {}
        for key, record in (records or {}).items():
            if not isinstance(record, dict):
                changed = True
                continue
            if float(record.get("expires") or 0) <= now:
                changed = True
                continue
            kind = str(record.get("kind") or "")
            area = str(record.get("area") or "")
            number = record.get("number")
            if document is not None and isinstance(number, int):
                pair = (kind, area)
                if pair not in born:
                    born[pair] = used_numbers(document, kind, area)
                if number in born[pair]:
                    # l'unità è nata: la prenotazione ha fatto il suo mestiere
                    changed = True
                    continue
            kept[key] = dict(record)
        return kept, changed

    def alive(self, room_id: str, document: Optional[Dict[str, Any]] = None
              ) -> List[Dict[str, Any]]:
        with self._lock_for(room_id):
            records = self._read(room_id)
            kept, changed = self._live(records, document)
            if changed:
                self.store.put(room_id, kept)
        return [dict(v) for _k, v in sorted(kept.items())]

    def ask(self, room_id: str, action: str, *, kind: Any, area: Any = "",
              number: Any = None, person: str, display: str = "",
              document: Optional[Dict[str, Any]] = None,
              force: bool = False, may_manage: bool = False) -> Dict[str, Any]:
        """→ `{ok, changed, reservation?, reason?, holder?, unit?}`.

        Si chiama `ask` e non `apply` di proposito: `apply` in questo server è
        il nome dell'arbitro delle operazioni (`room.apply`), che si chiama da
        un posto solo e lo sorveglia un test. Qui non si applica niente al
        grafo — si chiede un numero.
        """
        if action not in ACTIONS:
            raise NumberError(f"an action is one of {', '.join(ACTIONS)}")
        kind = check_kind(kind)
        area = check_area(area)
        if action in ("take", "release"):
            wanted = check_number(number)
        with self._lock_for(room_id):
            records = self._read(room_id)
            kept, changed = self._live(records, document)
            taken = used_numbers(document or {}, kind, area)
            now = float(self._wall())

            if action == "release":
                key = key_of(kind, area, wanted)
                current = kept.get(key)
                if current is None:
                    if changed:
                        self.store.put(room_id, kept)
                    return {"ok": True, "changed": False}
                if str(current.get("person")) == person or (force and may_manage):
                    kept.pop(key, None)
                    self.store.put(room_id, kept)
                    return {"ok": True, "changed": True}
                if changed:
                    self.store.put(room_id, kept)
                return {"ok": False, "holder": dict(current),
                        "reason": ("held by somebody else: only who holds it, or "
                                   "whoever manages the room (force), may release it")}

            if action == "next":
                highest = max([*taken.keys(),
                               *[int(r["number"]) for r in kept.values()
                                 if str(r.get("kind")) == kind
                                 and str(r.get("area") or "") == area
                                 and isinstance(r.get("number"), int)]],
                              default=0)
                wanted = highest + 1

            key = key_of(kind, area, wanted)
            if wanted in taken:
                if changed:
                    self.store.put(room_id, kept)
                where = f" in area {area}" if area else ""
                return {"ok": False, "unit": taken[wanted],
                        "reason": (f"{kind} {wanted}{where} is already a unit of this "
                                   f"room ({taken[wanted]}): ask for the next free "
                                   f"number, or say another one")}
            current = kept.get(key)
            if current is not None and str(current.get("person")) != person:
                if changed:
                    self.store.put(room_id, kept)
                return {"ok": False, "holder": dict(current),
                        "reason": (f"{kind} {wanted} is kept by somebody else until "
                                   f"they use it or let it go")}
            record = {"kind": kind, "area": area, "number": wanted,
                      "person": person, "display": display or person,
                      "since": float(current["since"]) if current else now,
                      "expires": now + TTL_SECONDS}
            kept[key] = record
            self.store.put(room_id, kept)
            return {"ok": True, "changed": True, "reservation": dict(record)}


#: Lo store di questo processo e le prenotazioni sopra di lui, costruiti
#: all'import come gli altri: una configurazione sbagliata si vede all'avvio.
NUMBERS_STORE: NumbersStore = numbers_store_from_env()
RESERVATIONS = Numbers(NUMBERS_STORE)
