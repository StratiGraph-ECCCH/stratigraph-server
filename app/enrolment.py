"""IL CODICE D'ISCRIZIONE — come si entra in un nodo da campo (E.D., 29 dic 2026).

MICRO «come si entra in un nodo da campo». Un nodo da campo non può far entrare
con ORCID, nemmeno quando c'è rete: non è registrato presso ORCID e non ha né
indirizzo fisso né dominio pubblico. In campo serve sempre una credenziale
personale, e farla mettere a mano dal gestore di ogni nodo, per ogni persona, è
«complicato e non pensato».

════════════════════════════════════════════════════════════════════════════════
## IL GIRO

1. **L'istituzionale**, quando emette il biglietto di gemellaggio, fa per
   ciascuna persona VERIFICATA del pacchetto un codice monouso (`make`): dieci
   caratteri in due gruppi, `K7Q4M-2XWPN`, presi a caso fra trentadue (circa 50
   bit). Il codice lo vede la persona — sull'istituzionale, entrata con ORCID
   (`GET /v1/me/enrolment-codes`) — e lo vede una volta l'operatore che emette,
   nella risposta, per chi deve riceverlo su carta.
2. **Il biglietto NON porta il codice.** Porta, per ciascuna persona, la sua
   verifica: un sale e lo scrypt del codice (`one_time_enrolment`). Chi trova
   il file del biglietto in una chiavetta non sa farne niente; il nodo da campo,
   che sta in una trincea, non tiene sul disco nessun codice in chiaro.
3. **Il campo**, accettando il biglietto, scrive le verifiche (`take`), con la
   loro scadenza. Chi arriva lì manda una volta iD, codice e la password che si
   sceglie (`POST /v1/enrol`, senza token: è proprio chi un token non può ancora
   averlo). Il codice si consuma all'uso, e non vale su nessun altro nodo: la
   verifica sta solo nel registro di QUESTO campo, ed è di QUESTO biglietto.

## PERCHÉ NON È UNA CREDENZIALE (e la guardia del biglietto resta in piedi)

`twinning._no_secrets` rifiuta ogni chiave che somigli a `password`, `secret`,
`token`, `hash`, e il blocco di qui non la tocca: si chiama
`one_time_enrolment`, ha un campo `what` che dice di sé che cos'è a chi apre il
file, e la sua forma è chiusa (`check_block`): solo le chiavi scritte qui, lo
schema scrypt di qui, un sale di 16 byte e una verifica di 32, e una durata che
non supera `MAX_HOURS`. Così il blocco non può diventare la tasca di una
credenziale vera — un hash della password di qualcuno messo lì dentro non
avrebbe la forma, e il biglietto non si firma né si accetta.

La differenza con la credenziale, detta una volta: una password vale finché
non si cambia, su ogni nodo dove sta, e il suo hash si attacca a forza bruta
per tutto quel tempo. Il codice d'iscrizione vale una volta, su un nodo, per
`VALID_HOURS` ore dall'accettazione del biglietto; ha cinquanta bit e sta dietro
uno scrypt, quindi la forza bruta sul file del biglietto non finisce prima che
il codice sia scaduto o usato; e dopo l'uso non apre più niente.

## LA SCADENZA (scelta del server, 29 dic 2026)

**72 ore dall'accettazione del biglietto sul campo**, mai oltre la fine della
campagna. Contate dall'accettazione e non dall'emissione perché prima non c'è
nessun posto dove usarlo: contate dall'emissione, il codice consumerebbe la sua
vita in viaggio, e un biglietto importato al sesto giorno dei suoi sette
lascerebbe un giorno solo. Tre giorni coprono l'arrivo, il montaggio del
campo e il primo accesso; chi arriva dopo chiede al gestore del campo, che la
password la può dare a mano come prima (`POST /v1/admin/people/{orcid}/password`).
Al più: sette giorni di biglietto più tre — dieci giorni dall'emissione.

## I TENTATIVI

Cinque codici sbagliati per lo stesso iD chiudono quel codice (`MAX_FAILURES`):
cinquanta bit non si indovinano a mano, ma una pagina aperta in rete locale sì
si prova a macchina. Chiuso vuol dire: il gestore del campo dà la password a
mano, o l'istituzionale emette un biglietto nuovo.
"""

from __future__ import annotations

import base64
import datetime
import hashlib
import hmac
import json
import pathlib
import secrets
import threading
from typing import Any, Dict, List, Optional, Tuple

from . import transfer

#: Quante ore vale un codice dall'accettazione del biglietto (scelta del
#: server, 29 dic 2026: il perché in testa al modulo).
VALID_HOURS = 72
#: Il tetto che un biglietto può chiedere: oltre, il blocco non ha la forma.
MAX_HOURS = 168
#: Codici sbagliati di fila che chiudono un codice.
MAX_FAILURES = 5

#: Il nome del blocco nel biglietto. Non somiglia a nessuna parola della
#: guardia, e non deve: dice che cos'è.
BLOCK = "one_time_enrolment"
#: Che cosa è, scritto nel biglietto per chi lo apre. Senza la parola
#: «password»: un biglietto continua a non contenerla, in nessun punto.
WHAT = ("one-time enrolment codes, not credentials: each lets one person, once, within "
        "valid_hours of this ticket's import, choose their own way in on that field node. "
        "Only a salted scrypt of each code travels; the code itself is told to the person "
        "at the institutional node")
#: Lo schema della verifica: scrypt, con i suoi parametri nel nome.
SCHEME = "scrypt-n16384-r8-p1"
_N, _R, _P = 16384, 8, 1

#: Trentadue caratteri senza quelli che si confondono (I, L, O, U): Crockford.
ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
LENGTH = 10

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


# ── il codice ────────────────────────────────────────────────────────────────

def new_code() -> str:
    raw = "".join(secrets.choice(ALPHABET) for _ in range(LENGTH))
    return f"{raw[:5]}-{raw[5:]}"


def normalize(code: Any) -> str:
    """Come la persona lo scrive: minuscole, spazi, trattini, O per 0, I e L
    per 1 — tutto torna alla forma del codice."""
    text = str(code or "").upper().translate(str.maketrans({"O": "0", "I": "1", "L": "1"}))
    return "".join(ch for ch in text if ch in ALPHABET)


def _digest(code: str, salt: bytes) -> bytes:
    return hashlib.scrypt(normalize(code).encode("ascii"), salt=salt, n=_N, r=_R, p=_P,
                          dklen=32)


def make(orcids: List[str], *, hours: int = VALID_HOURS) -> Tuple[Dict[str, str], Dict[str, Any]]:
    """`(codici in chiaro per iD, blocco per il biglietto)`. Il blocco porta
    solo sale e verifica; i codici restano all'istituzionale."""
    codes: Dict[str, str] = {}
    people: Dict[str, Dict[str, str]] = {}
    for orcid in sorted(set(orcids)):
        code = new_code()
        salt = secrets.token_bytes(16)
        codes[orcid] = code
        people[orcid] = {"salt": base64.b64encode(salt).decode("ascii"),
                         "digest": base64.b64encode(_digest(code, salt)).decode("ascii")}
    return codes, {"what": WHAT, "scheme": SCHEME, "valid_hours": int(hours), "people": people}


def check_block(block: Any) -> Optional[str]:
    """None se il blocco ha la sua forma chiusa, altrimenti perché no."""
    if not isinstance(block, dict):
        return f"«{BLOCK}» is not an object"
    extra = sorted(set(block) - {"what", "scheme", "valid_hours", "people"})
    if extra:
        return f"«{BLOCK}» carries {', '.join(extra)}, which it has no place for"
    if block.get("scheme") != SCHEME:
        return f"«{BLOCK}» says scheme {block.get('scheme')!r}, and this server knows {SCHEME}"
    hours = block.get("valid_hours")
    if not isinstance(hours, int) or isinstance(hours, bool) or not 1 <= hours <= MAX_HOURS:
        return f"«{BLOCK}».valid_hours is a whole number of hours, 1 to {MAX_HOURS}"
    people = block.get("people")
    if not isinstance(people, dict):
        return f"«{BLOCK}».people is an object, iD → its check"
    for orcid, row in people.items():
        if not isinstance(row, dict) or set(row) != {"salt", "digest"}:
            return f"«{BLOCK}».people.{orcid} carries exactly salt and digest"
        try:
            salt = base64.b64decode(str(row["salt"]), validate=True)
            digest = base64.b64decode(str(row["digest"]), validate=True)
        except (ValueError, TypeError):
            return f"«{BLOCK}».people.{orcid}: salt and digest are base64"
        if len(salt) != 16 or len(digest) != 32:
            return f"«{BLOCK}».people.{orcid}: a 16-byte salt and a 32-byte scrypt, nothing else"
    return None


# ── il registro del campo ────────────────────────────────────────────────────

def _path() -> Optional[pathlib.Path]:
    root = transfer._root()
    return (root / "enrolment.json") if root is not None else None


def _load() -> Dict[str, Dict[str, Any]]:
    path = _path()
    if path is None:
        return json.loads(json.dumps(_MEMORY))
    if path.is_file():
        return dict(json.loads(path.read_text(encoding="utf-8")))
    return {}


def _save(state: Dict[str, Dict[str, Any]]) -> None:
    path = _path()
    if path is None:
        _MEMORY.clear()
        _MEMORY.update(json.loads(json.dumps(state)))
        return
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    tmp.replace(path)


def _end_of(day: Optional[str]) -> Optional[datetime.datetime]:
    try:
        d = datetime.date.fromisoformat(str(day or ""))
    except ValueError:
        return None
    return datetime.datetime(d.year, d.month, d.day, 23, 59, 59, tzinfo=datetime.timezone.utc)


def take(block: Any, *, issuer: str, nonce: str, campaign_ends: Optional[str],
         now: Optional[datetime.datetime] = None) -> Dict[str, Any]:
    """Lato campo, all'accettazione: le verifiche del biglietto entrano nel
    registro. Una persona che aveva un codice da un biglietto di prima riceve
    quello nuovo (usato o no: un biglietto nuovo è una possibilità nuova).
    → `{"people": n, "valid_until": iso}`; nessun blocco → `{"people": 0}`."""
    if not block:
        return {"people": 0, "valid_until": None}
    why = check_block(block)
    if why:
        raise ValueError(why)
    now = now or _utcnow()
    until = now + datetime.timedelta(hours=int(block["valid_hours"]))
    ends = _end_of(campaign_ends)
    if ends is not None and ends < until:
        until = ends
    with _lock:
        state = _load()
        for orcid, row in (block.get("people") or {}).items():
            state[orcid] = {"salt": row["salt"], "digest": row["digest"],
                            "scheme": block["scheme"], "from": issuer, "nonce": nonce,
                            "taken_at": _iso(now), "valid_until": _iso(until),
                            "used_at": None, "failures": 0}
        _save(state)
    return {"people": len(block.get("people") or {}), "valid_until": _iso(until)}


class Refused(ValueError):
    """Un'iscrizione che non passa. `status` è il codice HTTP."""

    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status


def _ago(delta: datetime.timedelta) -> str:
    hours = int(delta.total_seconds()) // 3600
    days, hours = divmod(hours, 24)
    if days:
        return f"{days} day(s) and {hours} hour(s)" if hours else f"{days} day(s)"
    return f"{hours} hour(s)" if hours else "less than an hour"


def spend(orcid: str, code: str, then, *, now: Optional[datetime.datetime] = None) -> Dict[str, Any]:
    """Il codice di `orcid` verificato e, se `then()` riesce, consumato — sotto
    lo stesso lucchetto, così due richieste insieme non lo usano due volte.
    `then` è il lavoro (la password in Keycloak): se solleva, il codice resta
    com'era e l'eccezione passa. `Refused` con la frase per la persona."""
    now = now or _utcnow()
    with _lock:
        state = _load()
        entry = state.get(orcid)
        if not entry:
            raise Refused(404, (
                f"this field node holds no enrolment code for {orcid}: the code comes with the "
                "twinning ticket, for the people the institutional node attests. Ask the manager "
                "of this node to give you a password by hand"))
        if entry.get("used_at"):
            raise Refused(409, (
                f"the enrolment code for {orcid} was already used here on {entry['used_at']}: a "
                "code works once. Sign in with the password chosen then; if that was not you, "
                "tell the manager of this node now"))
        if int(entry.get("failures") or 0) >= MAX_FAILURES:
            raise Refused(423, (
                f"the enrolment code for {orcid} is closed after {MAX_FAILURES} wrong attempts. "
                "Ask the manager of this node for a password, or the institutional node for a "
                "new ticket"))
        until = _parse(entry.get("valid_until"))
        if until is None or now >= until:
            late = _ago(now - until) if until is not None else "some time"
            raise Refused(409, (
                f"the enrolment code for {orcid} expired {late} ago ({entry.get('valid_until')}): "
                f"a code is valid {VALID_HOURS} hours from the ticket's import. Ask the manager "
                "of this node to give you a password by hand"))
        salt = base64.b64decode(entry["salt"])
        if not normalize(code) or not hmac.compare_digest(
                _digest(code, salt), base64.b64decode(entry["digest"])):
            entry["failures"] = int(entry.get("failures") or 0) + 1
            state[orcid] = entry
            _save(state)
            left = MAX_FAILURES - entry["failures"]
            raise Refused(403, (
                "the enrolment code is not right"
                + (f": {left} attempt(s) left before it closes" if left > 0
                   else ": it is now closed. Ask the manager of this node for a password")))
        result = then()
        entry["used_at"] = _iso(now)
        state[orcid] = entry
        _save(state)
    return {"from": entry.get("from"), "used_at": entry["used_at"], "result": result}


def view(orcid: str) -> Optional[Dict[str, Any]]:
    """Lo stato del codice di un iD, senza verifica né sale."""
    entry = _load().get(orcid)
    if not entry:
        return None
    return {k: entry.get(k) for k in ("from", "taken_at", "valid_until", "used_at", "failures")}


# ── il codice emesso dal campo (E.D., 29 dic 2026) ───────────────────────────
#
# Chi arriva in cantiere senza essere nel biglietto non ha codice. Il gestore
# del nodo da campo gliene può emettere uno, per una persona sola, da
# consegnare a voce — dichiarando in quel momento l'iD della persona, di cui
# risponde (la rotta `POST /v1/admin/field/enrolment-code`). Stessa forma e
# stessa vita del codice del centro: dieci caratteri, una volta, 72 ore, mai
# oltre la fine della campagna. Il registro tiene chi l'ha emesso e quando;
# il codice in chiaro esce una volta sola, nella risposta.

FIELD_ISSUER = "field"


def holds_open(orcid: str, *, now: Optional[datetime.datetime] = None) -> Optional[Dict[str, Any]]:
    """Il codice di `orcid` ancora usabile qui (non usato, non scaduto, non
    chiuso), senza verifica né sale; None altrimenti."""
    now = now or _utcnow()
    entry = _load().get(orcid)
    if not entry or entry.get("used_at") or int(entry.get("failures") or 0) >= MAX_FAILURES:
        return None
    until = _parse(entry.get("valid_until"))
    if until is None or now >= until:
        return None
    return view(orcid)


def issue_here(orcid: str, *, by: Optional[str], campaign_ends: Optional[str],
               now: Optional[datetime.datetime] = None) -> Tuple[str, Dict[str, Any]]:
    """Un codice emesso dal campo per `orcid`: `(codice in chiaro, riga del
    registro senza verifica né sale)`. ValueError se ne ha già uno usabile."""
    now = now or _utcnow()
    until = now + datetime.timedelta(hours=VALID_HOURS)
    ends = _end_of(campaign_ends)
    if ends is not None and ends < until:
        until = ends
    code = new_code()
    salt = secrets.token_bytes(16)
    with _lock:
        state = _load()
        old = state.get(orcid)
        if old and not old.get("used_at") and int(old.get("failures") or 0) < MAX_FAILURES:
            still = _parse(old.get("valid_until"))
            if still is not None and now < still:
                raise ValueError(
                    f"{orcid} already holds an enrolment code here, valid until "
                    f"{old.get('valid_until')} (from «{old.get('from')}»): a second one would leave "
                    "two ways in. If it was lost, give the person a password by hand instead")
        state[orcid] = {"salt": base64.b64encode(salt).decode("ascii"),
                        "digest": base64.b64encode(_digest(code, salt)).decode("ascii"),
                        "scheme": SCHEME, "from": FIELD_ISSUER, "nonce": "",
                        "issued_by": by, "taken_at": _iso(now), "valid_until": _iso(until),
                        "used_at": None, "failures": 0}
        _save(state)
    return code, {**(view(orcid) or {}), "issued_by": by}


def issued_here(orcid: str) -> Optional[Dict[str, Any]]:
    """Se il codice di `orcid` l'ha emesso questo campo: chi e quando."""
    entry = _load().get(orcid)
    if not entry or entry.get("from") != FIELD_ISSUER:
        return None
    return {"issued_by": entry.get("issued_by"), "issued_at": entry.get("taken_at"),
            "used_at": entry.get("used_at")}
