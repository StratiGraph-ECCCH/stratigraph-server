"""IL BIGLIETTO DI GEMELLAGGIO — due nodi diventano una coppia in un giro solo.

E.D., 27 dicembre 2026 (MICRO «il biglietto e il ritiro»), in risposta allo
studio `em-design-gemellaggio-fcn-isn-20261226` §9. Prima di questo modulo il
gemellaggio erano quattro gesti a mano su due macchine: la fiducia
(`PUT /v1/admin/trusted-nodes/…`), l'indirizzo (`PUT /v1/admin/peers/…`), il
pacchetto delle persone, la politica. Qui diventano un biglietto e una ricevuta.

════════════════════════════════════════════════════════════════════════════════
## IL GIRO

1. **L'istituzionale emette un biglietto per QUEL campo** (`issue`): una busta
   firmata con la sua chiave (`transfer.sealed`), che porta chi la emette, la CA
   radice e l'URL a cui il campo risponde, le stanze assegnate, il pacchetto
   delle persone verificate (lo stesso di `people-transfer/export`, firmato a
   parte), le politiche iniziali, un nonce, la scadenza (sette giorni) e la
   data di fine campagna. L'impronta della chiave si legge a voce all'altra
   parte: è il momento in cui la fiducia passa fra due persone.
2. **Il campo lo accetta** (`check_ticket` e poi le scritture in `main.py`):
   la firma si verifica con la chiave che il biglietto stesso porta, e la
   fiducia viene dal confronto dell'impronta che l'operatore del campo DICHIARA
   di aver fatto — chi importa scrive l'impronta che ha sentito, e se non è
   quella il biglietto non entra. Il biglietto si consuma: il nonce si scrive
   qui con l'ora, e un secondo import risponde quando è stato usato.
3. **Il campo restituisce la ricevuta firmata** (`receipt`), con la sua chiave
   e la sua impronta; l'istituzionale la accetta (`take_receipt`) e da lì il
   campo è «visto», non più «atteso».

## LE DUE DATE

**La scadenza del biglietto** (sette giorni, E.D.): un biglietto perso non è
una chiave persa. **La fine della campagna**: il gemellaggio smette a quella
data, e lo dice — nel piano, nella consegna, nelle porte dell'istituzionale e
in `GET /v1/admin/peers` — invece di fallire in silenzio. La data è un giorno
(`YYYY-MM-DD`) e vale tutto quel giorno, in UTC: il primo giorno dopo, smette.

## DUE ISTITUZIONALI PER UN CAMPO

Non si costruisce (E.D., 27 dic) e non si impedisce: il registro qui sotto è
un dizionario per nome in tutte e due le direzioni, la lista di fiducia anche,
e `verified_by` dice già chi ha attestato chi. Un secondo biglietto da un
secondo istituzionale si accetta come il primo.

## NIENTE PASSWORD

Il biglietto non porta password, né hash, né token: la password la sceglie la
persona al primo accesso sul campo (`POST /v1/admin/people/{orcid}/password`,
che vale per chi è attestato da un nodo fidato). `issue` lo controlla prima di
firmare, perché un campo chiamato così in un pacchetto futuro non passi zitto.

## IL CODICE D'ISCRIZIONE (E.D., 29 dic 2026)

Il biglietto porta, per ciascuna persona verificata, la VERIFICA di un codice
d'iscrizione monouso (`one_time_enrolment`, `app/enrolment.py`): un sale e lo
scrypt di un codice di cinquanta bit che vale una volta, su quel campo, per 72
ore dall'accettazione. Il codice in chiaro resta all'istituzionale e lo riceve
la persona; con quel codice sceglie la sua password sul campo, una volta.
Non è una credenziale, e la guardia qui sotto non è stata toccata: `_SECRETS`
è lo stesso, il blocco ha un nome che dice che cos'è, e la sua forma è chiusa
(`enrolment.check_block`) — firmare o accettare un biglietto dove dentro c'è
altro, o un hash che non ha la forma di quella verifica, si rifiuta.
"""

from __future__ import annotations

import base64
import datetime
import json
import pathlib
import secrets
import threading
from typing import Any, Dict, List, Optional, Tuple

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from . import enrolment, transfer

#: Le due parole delle buste del gemellaggio, ognuna per la sua porta.
TICKET = "em-twinning-ticket"
RECEIPT = "em-twinning-receipt"

#: Quanto vale un biglietto (E.D., 27 dic 2026): sette giorni.
TICKET_DAYS = 7

#: Le chiavi che un biglietto non porta mai, a nessuna profondità.
_SECRETS = ("password", "secret", "token", "hash")

_lock = threading.Lock()
_MEMORY: Dict[str, Any] = {}


def _utcnow() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)


def _iso(moment: datetime.datetime) -> str:
    return moment.astimezone(datetime.timezone.utc).replace(microsecond=0).isoformat()


def _parse(text: Any) -> Optional[datetime.datetime]:
    try:
        got = datetime.datetime.fromisoformat(str(text or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return got if got.tzinfo else got.replace(tzinfo=datetime.timezone.utc)


def read_day(text: Any) -> Optional[str]:
    """`YYYY-MM-DD`, o None."""
    try:
        return datetime.date.fromisoformat(str(text or "").strip()).isoformat()
    except ValueError:
        return None


def spoken(fp: str) -> str:
    """L'impronta come si legge a voce: gruppi di due cifre, separati da spazi."""
    return " ".join(p for p in str(fp or "").replace(":", " ").split() if p)


def _same_fingerprint(a: str, b: str) -> bool:
    norm = lambda s: "".join(ch for ch in str(s or "").lower() if ch in "0123456789abcdef")  # noqa: E731
    return bool(norm(a)) and norm(a) == norm(b)


# ── il registro: chi ho gemellato, e da chi sono stato gemellato ─────────────

def _path() -> Optional[pathlib.Path]:
    root = transfer._root()
    return (root / "twinning.json") if root is not None else None


def _load() -> Dict[str, Any]:
    path = _path()
    if path is None:
        raw = dict(_MEMORY)
    elif path.is_file():
        raw = json.loads(path.read_text(encoding="utf-8"))
    else:
        raw = {}
    return {"issued": dict(raw.get("issued") or {}), "accepted": dict(raw.get("accepted") or {})}


def _save(state: Dict[str, Any]) -> None:
    path = _path()
    if path is None:
        _MEMORY.clear()
        _MEMORY.update(json.loads(json.dumps(state)))
        return
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    tmp.replace(path)


def issued() -> Dict[str, Dict[str, Any]]:
    """I campi che questo nodo ha gemellato (lato istituzionale), per nome."""
    return _load()["issued"]


def accepted() -> Dict[str, Dict[str, Any]]:
    """Gli istituzionali che hanno gemellato questo nodo (lato campo), per il
    nome con cui questo nodo li tiene nella lista di fiducia."""
    return _load()["accepted"]


# ── la fine della campagna ───────────────────────────────────────────────────

def ended(campaign_ends: Optional[str], *, today: Optional[datetime.date] = None) -> bool:
    day = read_day(campaign_ends)
    if not day:
        return False
    return (today or _utcnow().date()) > datetime.date.fromisoformat(day)


def ended_sentence(name: str, campaign_ends: str, *, side: str) -> str:
    if side == "field":
        return (f"the twinning with «{name}» ended on {campaign_ends} (the end of the campaign "
                "written in its ticket): this node no longer plans, sends or takes anything with "
                "it. What is here stays here; a new campaign is a new ticket from the "
                "institutional node")
    return (f"the twinning of the field node «{name}» ended on {campaign_ends} (the end of the "
            "campaign written in its ticket): this node no longer accepts or serves anything for "
            "it. A new campaign is a new ticket")


def peer_ended(name: str, *, today: Optional[datetime.date] = None) -> str:
    """Lato campo: la frase se il gemellaggio con il pari `name` è finito, o ''."""
    got = accepted().get(name)
    if got and ended(got.get("campaign_ends"), today=today):
        return ended_sentence(name, str(got.get("campaign_ends")), side="field")
    return ""


def field_of_sender(sender: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    """Lato istituzionale: il campo che firma come `sender` (il nome che il
    campo dà a sé stesso, scritto dalla ricevuta), o None."""
    for name, entry in issued().items():
        if entry.get("signs_as") == sender or (not entry.get("signs_as") and name == sender):
            return name, entry
    return None


def sender_ended(sender: str, *, today: Optional[datetime.date] = None) -> str:
    """Lato istituzionale: la frase se il campo che firma come `sender` è oltre
    la fine della sua campagna, o ''. Un nodo fidato senza biglietto (il
    gemellaggio a mano di prima) non ha una data, e non finisce."""
    got = field_of_sender(sender)
    if got and ended(got[1].get("campaign_ends"), today=today):
        return ended_sentence(got[0], str(got[1].get("campaign_ends")), side="central")
    return ""


def describe_peer(name: str) -> Optional[Dict[str, Any]]:
    """Per `GET /v1/admin/peers`: il gemellaggio con questo pari, se c'è."""
    got = accepted().get(name)
    if not got:
        return None
    ends = str(got.get("campaign_ends") or "")
    done = ended(ends)
    return {"campaign_ends": ends, "ended": done, "rooms": list(got.get("rooms") or []),
            "accepted_at": got.get("used_at"),
            "why": ended_sentence(name, ends, side="field") if done else ""}


# ── emettere ─────────────────────────────────────────────────────────────────

def _no_secrets(value: Any, where: str = "ticket") -> None:
    if isinstance(value, dict):
        for k, v in value.items():
            if any(s in str(k).lower() for s in _SECRETS):
                raise ValueError(f"a twinning ticket carries no secret: «{where}.{k}» "
                                 "has no place in it")
            _no_secrets(v, f"{where}.{k}")
    elif isinstance(value, list):
        for i, v in enumerate(value):
            _no_secrets(v, f"{where}[{i}]")


def issue(*, sender: str, field: str, url: str, ca: str, rooms: List[str],
          people: Dict[str, Any], policies: Dict[str, Any], campaign_ends: str,
          by: Optional[str], now: Optional[datetime.datetime] = None,
          operators: Optional[List[str]] = None,
          enrolment_codes: Optional[Tuple[Dict[str, str], Dict[str, Any]]] = None
          ) -> Dict[str, Any]:
    """Il biglietto, firmato, e la riga «atteso» nel registro. ValueError: niente scritto.

    `operators` (E.D., 27 dic 2026, domanda 8): gli iD che gestiranno il campo,
    in chiaro e firmati dentro il biglietto — è il centro a sapere chi gestirà
    quel campo. Il loro profilo proposto (`super`) sta anche nelle righe delle
    persone; l'accettazione lo applica solo a chi il campo non ha ancora.

    `enrolment_codes` (29 dic 2026): `(codici in chiaro, blocco)` da
    `enrolment.make`. Il blocco entra nel biglietto firmato; i codici in
    chiaro restano qui, nel registro, per la persona che li chiede entrando
    con ORCID (`GET /v1/me/enrolment-codes`), e non escono mai nella vista
    degli operatori (`view_issued`)."""
    now = now or _utcnow()
    ends = read_day(campaign_ends)
    if not ends:
        raise ValueError("`campaign_ends` is a day, YYYY-MM-DD: the end of the campaign, after "
                         "which the twinning stops and says so")
    if ended(ends, today=now.date()):
        raise ValueError(f"the campaign ends on {ends}, which is already past: a ticket for a "
                         "finished campaign would be refused the day it is used")
    if not rooms:
        raise ValueError("a ticket assigns at least one room: a field node sees only the rooms "
                         "of its ticket")
    body = {"to": field, "url": url, "ca": ca, "rooms": sorted(set(rooms)),
            "people": people, "operators": sorted(set(operators or [])),
            "policies": policies, "nonce": secrets.token_hex(16),
            "expires_at": _iso(now + datetime.timedelta(days=TICKET_DAYS)),
            "campaign_ends": ends, "made_by": by}
    codes: Dict[str, str] = {}
    if enrolment_codes is not None:
        codes, block = enrolment_codes
        why = enrolment.check_block(block)
        if why:
            raise ValueError(f"the enrolment block will not be signed: {why}")
        body[enrolment.BLOCK] = block
    _no_secrets({k: v for k, v in body.items() if k != "people"})
    _no_secrets([{k: v for k, v in p.items()} for p in (people or {}).get("people") or []],
                "ticket.people")
    ticket = transfer.sealed(TICKET, sender, **body)
    with _lock:
        state = _load()
        before = state["issued"].get(field) or {}
        state["issued"][field] = {
            "state": "expected", "nonce": body["nonce"], "rooms": body["rooms"],
            "campaign_ends": ends, "issued_at": ticket["made_at"], "issued_by": by,
            "expires_at": body["expires_at"], "url": url, "operators": body["operators"],
            # a ticket issued again for a field already seen keeps what the
            # field said about itself until its next receipt replaces it
            "signs_as": before.get("signs_as"), "field_key": before.get("field_key"),
            "field_fingerprint": before.get("field_fingerprint"),
            "seen_at": before.get("seen_at"), "previous_state": before.get("state"),
            # i codici d'iscrizione in chiaro, per la persona e per nessun altro;
            # valgono al più fino alla scadenza del biglietto più le loro ore
            "enrolment_codes": dict(codes),
            "enrolment_until": _iso(now + datetime.timedelta(days=TICKET_DAYS)
                                    + datetime.timedelta(hours=enrolment.VALID_HOURS))
            if codes else None}
        _save(state)
    return ticket


# ── accettare (lato campo) ───────────────────────────────────────────────────

def _self_signed(package: Any, fmt: str) -> Tuple[bool, str, Dict[str, Any], str]:
    """`(buono, perché, contenuto, chiave)`: la firma verificata con la chiave
    che la busta stessa porta. Dice solo che il contenuto non è cambiato; chi
    sia il firmatario lo dice l'impronta confrontata a voce."""
    if not isinstance(package, dict) or package.get("format") != fmt:
        return False, f"not a «{fmt}» envelope", {}, ""
    if int(package.get("version") or 0) != transfer.VERSION:
        return False, f"version {package.get('version')} is not understood here", {}, ""
    payload = {k: v for k, v in package.items() if k not in ("signature", "public_key")}
    key = transfer.valid_public_key(str(package.get("public_key") or ""))
    if not key:
        return False, "the envelope carries no Ed25519 public key", payload, ""
    try:
        Ed25519PublicKey.from_public_bytes(base64.b64decode(key)).verify(
            base64.b64decode(str(package.get("signature") or ""), validate=True),
            transfer._canonical(payload))
    except (ValueError, TypeError, InvalidSignature):
        return False, ("the signature does not match the content: the envelope was changed "
                       "after it was signed"), payload, key
    return True, "", payload, key


class Refused(ValueError):
    """Un biglietto o una ricevuta che non entrano. `status` è il codice HTTP."""

    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status


def _ago(delta: datetime.timedelta) -> str:
    seconds = int(delta.total_seconds())
    days, rest = divmod(seconds, 86400)
    hours = rest // 3600
    if days:
        return f"{days} day(s) and {hours} hour(s)" if hours else f"{days} day(s)"
    if hours:
        return f"{hours} hour(s)"
    return f"{max(1, rest // 60)} minute(s)"


def check_ticket(ticket: Any, *, fingerprint: str, name: str,
                 now: Optional[datetime.datetime] = None) -> Tuple[Dict[str, Any], str]:
    """Il biglietto, verificato, prima di scrivere qualunque cosa:
    `(contenuto, chiave dell'istituzionale)`, o `Refused` con la frase."""
    now = now or _utcnow()
    good, why, payload, key = _self_signed(ticket, TICKET)
    if not good:
        raise Refused(400 if not key else 403, f"the ticket was not taken: {why}")
    real = transfer.fingerprint(key)
    if not str(fingerprint or "").strip():
        raise Refused(400, (
            "say the fingerprint you compared (`fingerprint`): the institutional node shows it "
            f"when it issues the ticket, and its operator reads it to you. This ticket's is "
            f"{spoken(real)} — if that is not what you were read, do not import it"))
    if not _same_fingerprint(fingerprint, real):
        raise Refused(409, (
            f"the fingerprint you were read ({spoken(fingerprint)}) is not the ticket's "
            f"({spoken(real)}): this ticket is not from the node you spoke with. Nothing was "
            "written"))
    used = accepted()
    for there, entry in used.items():
        if entry.get("nonce") == payload.get("nonce"):
            raise Refused(409, (
                f"this ticket was already used here on {entry.get('used_at')} (by "
                f"{entry.get('used_by') or 'the dev mode'}, for «{there}»): a ticket is used "
                "once. Ask the institutional node for a new one"))
    expires = _parse(payload.get("expires_at"))
    if expires is None:
        raise Refused(400, "the ticket says no expiry: it was not made by this server")
    if now >= expires:
        raise Refused(409, (
            f"the ticket expired {_ago(now - expires)} ago ({payload.get('expires_at')}): a ticket "
            f"is valid {TICKET_DAYS} days, so that a lost one is not a lost key. Ask the "
            "institutional node for a new one"))
    ends = read_day(payload.get("campaign_ends"))
    if not ends:
        raise Refused(400, "the ticket says no end of campaign")
    if ended(ends, today=now.date()):
        raise Refused(409, ended_sentence(name, ends, side="field"))
    if not payload.get("url"):
        raise Refused(400, "the ticket says no address to answer at")
    if payload.get(enrolment.BLOCK) is not None:
        why = enrolment.check_block(payload.get(enrolment.BLOCK))
        if why:
            raise Refused(400, f"the ticket's enrolment codes do not read: {why}. Nothing was "
                               "written")
    try:
        _no_secrets({k: v for k, v in payload.items() if k != "people"})
    except ValueError as exc:
        raise Refused(400, f"{exc}. Nothing was written") from None
    return payload, key


def record_accepted(name: str, payload: Dict[str, Any], key: str, *, by: Optional[str]) -> Dict[str, Any]:
    with _lock:
        state = _load()
        state["accepted"][name] = {
            "nonce": payload.get("nonce"), "used_at": _iso(_utcnow()), "used_by": by,
            "issuer": payload.get("from"), "issuer_fingerprint": transfer.fingerprint(key),
            "as": payload.get("to"), "rooms": list(payload.get("rooms") or []),
            "campaign_ends": payload.get("campaign_ends"), "url": payload.get("url")}
        _save(state)
        return state["accepted"][name]


def receipt(*, sender: str, payload: Dict[str, Any],
            enrolment_valid_until: Optional[str] = None,
            sign_in: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """La ricevuta del campo, firmata con la sua chiave: risale all'istituzionale.

    Dal 29 dic 2026 porta anche, firmati: fin quando valgono i codici
    d'iscrizione (calcolato dal campo all'accettazione, così la cartolina
    stampata al centro dice la data vera), e con che regime d'accesso si entra
    nel campo (`field_entry.declaration`: il minimo della password, l'ingresso
    col nome) — una firma vale quanto la porta da cui è entrata, e chi al
    centro riceve un grafo da lì lo deve poter sapere."""
    key = transfer.public_b64()
    extra: Dict[str, Any] = {}
    if enrolment_valid_until:
        extra["enrolment_valid_until"] = enrolment_valid_until
    if sign_in:
        extra["sign_in"] = sign_in
    return transfer.sealed(RECEIPT, sender, to=payload.get("from"), field=payload.get("to"),
                           nonce=payload.get("nonce"), node=sender,
                           fingerprint=transfer.fingerprint(key), **extra)


# ── la ricevuta (lato istituzionale) ─────────────────────────────────────────

def take_receipt(envelope: Any, *, me: str, by: Optional[str]) -> Dict[str, Any]:
    """La ricevuta accettata: il campo diventa «visto», e la sua chiave entra
    nella lista di fiducia sotto il nome con cui il campo firma. `Refused`."""
    good, why, payload, key = _self_signed(envelope, RECEIPT)
    if not good:
        raise Refused(400 if not key else 403, f"the receipt was not taken: {why}")
    field = str(payload.get("field") or "")
    if str(payload.get("to") or "") != me:
        raise Refused(409, f"the receipt is addressed to «{payload.get('to')}», not to this "
                           f"node («{me}»)")
    with _lock:
        state = _load()
        entry = state["issued"].get(field)
        if not entry:
            raise Refused(404, f"this node issued no ticket for «{field}»")
        if entry.get("nonce") != payload.get("nonce"):
            raise Refused(409, (
                f"the receipt answers a ticket for «{field}» that is not the last one issued "
                "here: an older ticket, or another node's. Issue a new one"))
        if entry.get("state") == "seen":
            if entry.get("field_key") == key:
                return {**entry, "field": field, "already": True}
            raise Refused(409, (
                f"«{field}» was already seen on {entry.get('seen_at')} with the key "
                f"{spoken(entry.get('field_fingerprint') or '')}; this receipt is signed with "
                f"{spoken(transfer.fingerprint(key))}. The same ticket imported on two nodes: "
                "issue a new ticket for the second"))
        signs_as = str(payload.get("node") or payload.get("from") or field)
        entry.update({"state": "seen", "seen_at": _iso(_utcnow()), "seen_by": by,
                      "signs_as": signs_as, "field_key": key,
                      "field_fingerprint": transfer.fingerprint(key)})
        # dalla ricevuta firmata (29 dic 2026): la scadenza vera dei codici, e
        # il regime d'accesso che il campo dichiara
        if _parse(payload.get("enrolment_valid_until")) is not None:
            entry["enrolment_valid_until"] = str(payload.get("enrolment_valid_until"))
        if isinstance(payload.get("sign_in"), dict):
            entry["field_sign_in"] = {k: payload["sign_in"].get(k)
                                      for k in ("regime", "min_length", "by_name", "it", "en")}
        state["issued"][field] = entry
        _save(state)
    transfer.trust(signs_as, key, by)
    return {**entry, "field": field, "already": False}


def my_codes(orcid: str, *, now: Optional[datetime.datetime] = None) -> List[Dict[str, Any]]:
    """Lato istituzionale: i codici d'iscrizione di `orcid` ancora utilizzabili,
    uno per campo. Qui non si sa se il campo l'ha già consumato: lo dice il
    campo, alla prova."""
    now = now or _utcnow()
    out = []
    for name, entry in sorted(issued().items()):
        code = (entry.get("enrolment_codes") or {}).get(orcid)
        until = _parse(entry.get("enrolment_until"))
        if not code or until is None or now >= until or ended(entry.get("campaign_ends"),
                                                               today=now.date()):
            continue
        out.append({"field": name, "code": code, "campaign_ends": entry.get("campaign_ends"),
                    "ticket_expires_at": entry.get("expires_at"),
                    "valid_hours": enrolment.VALID_HOURS, "usable_until_at_most": _iso(until)})
    return out


def cards(name: str, *, now: Optional[datetime.datetime] = None) -> Dict[str, Any]:
    """Lato istituzionale: per la stampa delle cartoline, i codici in chiaro di
    un campo e fin quando valgono. La data esatta c'è se la ricevuta l'ha
    portata (il campo la calcola all'accettazione); prima, c'è il più tardi
    possibile — la scadenza del biglietto più le ore del codice, mai oltre la
    fine della campagna. `Refused` se non c'è niente da stampare."""
    now = now or _utcnow()
    entry = issued().get(name)
    if not entry:
        raise Refused(404, f"this node issued no ticket for «{name}»")
    if ended(entry.get("campaign_ends"), today=now.date()):
        raise Refused(409, ended_sentence(name, str(entry.get("campaign_ends")), side="central"))
    codes = dict(entry.get("enrolment_codes") or {})
    if not codes:
        raise Refused(404, (f"the ticket for «{name}» carries no enrolment codes: nobody in it "
                            "was verified by ORCID here when it was issued"))
    exact = _parse(entry.get("enrolment_valid_until"))
    ends = enrolment._end_of(entry.get("campaign_ends"))
    if exact is not None:
        until, known = exact, True
    else:
        until = _parse(entry.get("enrolment_until"))
        if until is not None and ends is not None and ends < until:
            until = ends
        known = False
    if until is not None and now >= until:
        raise Refused(409, (f"the enrolment codes for «{name}» expired on {_iso(until)}: a new "
                            "ticket brings new ones"))
    return {"field": name, "state": entry.get("state"), "campaign_ends": entry.get("campaign_ends"),
            "valid_hours": enrolment.VALID_HOURS, "valid_until": _iso(until) if until else None,
            "valid_until_known": known, "codes": codes}


def view_issued(name: str, entry: Dict[str, Any], *, now: Optional[datetime.datetime] = None
                ) -> Dict[str, Any]:
    """Un campo, come lo vede un operatore dell'istituzionale."""
    now = now or _utcnow()
    state = str(entry.get("state") or "expected")
    why = ""
    if ended(entry.get("campaign_ends"), today=now.date()):
        state, why = "ended", ended_sentence(name, str(entry.get("campaign_ends")), side="central")
    elif state == "expected":
        expires = _parse(entry.get("expires_at"))
        if expires is not None and now >= expires:
            state = "expired"
            why = (f"the ticket expired {_ago(now - expires)} ago and its receipt never came "
                   "back: issue a new one")
    out = {k: v for k, v in entry.items()
           if k not in ("nonce", "field_key", "enrolment_codes", "enrolment_until")}
    out["enrolment_codes"] = len(entry.get("enrolment_codes") or {})
    out.update({"field": name, "state": state, "why": why})
    return out
