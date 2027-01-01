"""ENTRARE IN UN NODO DA CAMPO COL TELEFONO (E.D., 29 dic 2026).

Seguito del codice d'iscrizione (`app/enrolment.py`). Un ORCID sono sedici
cifre coi trattini: digitarlo su un telefono, in cantiere, con le mani sporche,
è quello che rende impraticabile l'accesso al nodo da campo, più della
password. Le cinque decisioni sono di E.D.; qui c'è come il server le realizza.

════════════════════════════════════════════════════════════════════════════════
## 1 · LA CARTOLINA COL QR

Il QR porta un **indirizzo del nodo da campo**, e i dati stanno nel
**frammento** (dopo `#`):

    https://<il nodo da campo>/home/enrol.html#v=1&id=<iD>&n=<nome>&c=<codice>

Perché un URL e non un blocco di testo: il lettore della fotocamera di un
telefono qualunque, iPhone o Android, apre un URL con un tocco e un testo no —
mostra un testo e basta, e chi lo legge dovrebbe copiarlo a mano in una
pagina, che è proprio la cosa da evitare. Un URL è il formato noto per «apri
questo, con questi dati»; un blocco di testo nostro sarebbe un formato
inventato che solo StratiField e la console saprebbero leggere. Senza rete
funziona, perché l'indirizzo è quello del nodo da campo sulla rete del
cantiere, la stessa a cui il telefono è attaccato: non serve internet.

Perché il frammento: il frammento di un URL **non esce dal telefono**. Il
browser non lo manda al server nella richiesta, quindi non finisce nei log
del proxy né in quelli del nodo; lo legge la pagina, e la pagina manda iD,
codice e password scelta con `POST /v1/enrol`, nel corpo, come prima. Il
codice non è una credenziale (vale una volta, tre giorni, su quel nodo), ma
non c'è motivo di spargerlo per i log.

L'istituzionale non sa a che indirizzo risponde il campo sulla rete del
cantiere: chi stampa lo scrive, ogni volta (il pannello della
sincronizzazione non tiene niente sul dispositivo).

## 2 · SI ENTRA ANCHE COL COGNOME — e due cognomi uguali

Solo su un nodo che dà password sue (un istituzionale resta ORCID e basta). La
persona scrive il cognome, o il nome, o tutti e due, e la password. Il nodo
cerca nel suo registro le persone il cui nome contiene TUTTE le parole scritte
(senza maiuscole e senza accenti), e prova la password su ciascuna, in Keycloak.

**Due persone con lo stesso cognome si distinguono con la password**, non con
l'iD: due Rossi hanno ciascuno la sua password, e il nodo prova quella scritta
su tutti e due; entra quello per cui è giusta. Nessun elenco di omonimi si
mostra, nessun iD si mette in piazza. Solo se la stessa password vale per tutti
e due — cosa che può succedere solo a chi la conosce — il nodo chiede di
scrivere anche il nome. Un nome che non corrisponde a nessuno risponde con la
stessa frase, lo stesso codice e circa lo stesso tempo di una password
sbagliata: non dice se quella persona esista.

Il token si chiede a Keycloak con il client riservato del nodo (`em-server`,
che sul nodo da campo ha il suo segreto `DEV_CLIENT_SECRET` e la concessione
diretta già accesa), quindi il realm dei nodi già montati non cambia. Il
rinnovo passa dal nodo per la stessa ragione (`/v1/field-sign-in/refresh`).

## 3 · IL MINIMO DELLA PASSWORD SU UN NODO DA CAMPO, DICHIARATO

Quattro caratteri su un nodo che si dichiara da campo (`EM_NODE_KIND=field`),
otto altrove. Il nodo lo DICHIARA: una firma vale quanto la porta da cui è
entrata. Il blocco `sign_in` sta nella carta del nodo (`GET /v1/node`), nel
preflight, in `GET /v1/auth-config`, e viaggia nella ricevuta del gemellaggio,
così l'istituzionale tiene, per ogni campo, con che regime d'accesso firmano
le persone di lì.

## 5 · IL CODICE EMESSO DAL CAMPO

In `app/enrolment.py` (`issue_here`) e nella rotta. Qui solo le parole che
chi lo emette e chi lo riceve leggono, perché sono la parte che conta.
"""

from __future__ import annotations

import os
import threading
import time
import unicodedata
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple

from . import node_kind

#: Il minimo su un nodo che si dichiara da campo (E.D., 29 dic 2026).
FIELD_MIN_LENGTH = 4
#: Il minimo altrove: invariato.
STANDARD_MIN_LENGTH = 8


def _env(environ: Optional[Dict[str, str]]) -> Dict[str, str]:
    return environ if environ is not None else os.environ  # type: ignore[return-value]


def is_field(environ: Optional[Dict[str, str]] = None) -> bool:
    return node_kind.kind(environ) == "field"


def min_length(environ: Optional[Dict[str, str]] = None) -> int:
    return FIELD_MIN_LENGTH if is_field(environ) else STANDARD_MIN_LENGTH


def min_length_for(orcid: Optional[str], environ: Optional[Dict[str, str]] = None) -> int:
    """Il minimo per QUESTA persona (E.D., 1 gen 2027): la password debole è della
    persona, non del nodo. Un utente di collaudo (`people.is_trial_user`) ha il
    minimo del campo su ogni nodo; tutti gli altri quello del nodo."""
    n = min_length(environ)
    if n <= FIELD_MIN_LENGTH or not orcid:
        return n
    from . import people
    try:
        person = people.registry().get(people.normalize(orcid) or "")
    except (OSError, ValueError):
        return n
    return FIELD_MIN_LENGTH if people.is_trial_user(person) else n


# ── 3 · la dichiarazione ─────────────────────────────────────────────────────

def declaration(environ: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """Il blocco `sign_in`: con che regime d'accesso si entra qui. Sempre
    presente, sulla carta e nella ricevuta del gemellaggio."""
    n = min_length(environ)
    from . import trial
    try:
        testers = trial.count(environ)
    except (OSError, ValueError):
        testers = 0
    if is_field(environ):
        return {"regime": "field", "min_length": n, "by_name": True,
                "it": (f"Nodo da campo: le password devono avere almeno {n} caratteri, perché "
                       "si scrivono molte volte al giorno su un telefono, sulla rete del "
                       "cantiere. Quello che si firma qui è entrato da questa porta."),
                "en": (f"Field node: passwords need at least {n} characters, because they are "
                       "typed many times a day on a phone, on the site's own network. What is "
                       "signed here came in through this door.")}
    if node_kind.kind(environ) == "institutional" and testers:
        # E.D., 1 Jan 2027: an institutional node with TRIAL USERS. ORCID for
        # everybody, the node's password for them only — said here too,
        # because a signature is worth the door it came through.
        return {"regime": "trial", "min_length": n, "by_name": False, "trial": True,
                "trial_users": testers, "trial_min_length": FIELD_MIN_LENGTH,
                "it": (f"Nodo istituzionale con {testers} utenti di collaudo: si entra con ORCID, "
                       "e soltanto gli utenti di collaudo entrano con una password del nodo, di "
                       f"almeno {FIELD_MIN_LENGTH} caratteri. Quello che firmano loro è entrato "
                       "da questa porta, non da ORCID."),
                "en": (f"Institutional node with {testers} trial users: people sign in with "
                       "ORCID, and only the trial users sign in with a password of the node, of "
                       f"at least {FIELD_MIN_LENGTH} characters. What they sign came in through "
                       "this door, not through ORCID.")}
    gives = node_kind.gives_field_passwords(environ)
    out = {"regime": "standard" if gives else "orcid", "min_length": n, "by_name": False,
           "it": (f"Le password di questo nodo hanno almeno {n} caratteri." if gives else
                  "Su questo nodo si entra con ORCID: non dà password sue."),
           "en": (f"Passwords on this node have at least {n} characters." if gives else
                  "On this node people sign in with ORCID: it gives no passwords of its own.")}
    if testers and gives:
        # gli utenti di collaudo hanno il minimo del campo anche qui
        out["trial_users"] = testers
        out["trial_min_length"] = FIELD_MIN_LENGTH
        out["it"] += (f" I {testers} utenti di collaudo ne hanno almeno {FIELD_MIN_LENGTH}, per "
                      "scelta.")
        out["en"] += (f" Its {testers} trial users have at least {FIELD_MIN_LENGTH}, on purpose.")
    return out


def preflight_line(environ: Optional[Dict[str, str]] = None) -> str:
    """La riga del preflight, o '' quando il regime è quello di sempre."""
    if not is_field(environ):
        return ""
    return (f"FIELD SIGN-IN (EM_NODE_KIND=field): passwords of at least {FIELD_MIN_LENGTH} "
            f"characters (elsewhere {STANDARD_MIN_LENGTH}), and people may sign in with their "
            "name instead of their iD. Declared on GET /v1/node (sign_in) and in the twinning "
            "receipt: what is signed here came in through this door.")


# ── 5 · le parole di chi emette un codice dal campo ──────────────────────────

RISK_IT = ("Scrivi l'ORCID di questa persona con cura e controllalo con lei: se è sbagliato, "
           "quando il campo tornerà a parlare con l'istituzionale il suo lavoro resterà "
           "appeso a un'identità che non esiste, e non si riconcilierà più da solo. Chi emette "
           "il codice risponde di questo iD.")
RISK_EN = ("Write this person's ORCID carefully and check it with them: if it is wrong, when "
           "this field talks to the institutional node again their work will hang on an "
           "identity that does not exist, and it will not reconcile by itself. Whoever issues "
           "the code answers for this iD.")
ACCESS_IT = ("Quando sarà riconciliata, questa persona avrà accesso ai nodi da campo e alle sole "
             "stanze in cui è stata aggiunta, e a niente altro: nessun progetto le si apre per "
             "il fatto di essere stata riconciliata.")
ACCESS_EN = ("Once reconciled, this person has access to the field nodes and to the rooms they "
             "were added to, and to nothing else: no project opens to them because they were "
             "reconciled.")


def orcid_problem(raw: Any) -> Optional[str]:
    """None se `raw` è un iD ORCID con la cifra di controllo giusta, altrimenti
    perché no — senza mai proporre una correzione."""
    from .accredited import check_digit_ok, normalize
    key = normalize(raw) or ""
    digits = key.replace("-", "")
    if len(digits) != 16 or not digits[:15].isdigit() or not (digits[15].isdigit()
                                                               or digits[15] == "X"):
        return (f"{str(raw or '').strip()!r} is not shaped like an ORCID iD: sixteen characters "
                "in four groups of four, 0000-0000-0000-0000, the last one a digit or X")
    if not check_digit_ok(f"{digits[0:4]}-{digits[4:8]}-{digits[8:12]}-{digits[12:16]}"):
        return (f"{key} is not an ORCID iD: its last character is the check digit of the other "
                "fifteen, and here it does not match. One of the digits is wrong, or two are "
                "swapped: ask the person to read their iD again, from orcid.org or from their "
                "card. This node will not guess which one")
    return None


# ── 1 · il contenuto del QR ──────────────────────────────────────────────────

def card_url(field_base: str, orcid: str, name: str, code: str) -> str:
    """L'indirizzo che il QR porta: la pagina d'iscrizione del nodo da campo,
    con iD, nome e codice nel frammento (che non esce dal telefono)."""
    base = str(field_base or "").rstrip("/")
    frag = urllib.parse.urlencode({"v": "1", "id": orcid, "n": name or "", "c": code},
                                  quote_via=urllib.parse.quote)
    return f"{base}/home/enrol.html#{frag}"


def read_card_url(url: str) -> Dict[str, str]:
    """Il contrario di `card_url`, per le prove e per chi vuole capire un QR."""
    frag = urllib.parse.urlsplit(url).fragment
    got = dict(urllib.parse.parse_qsl(frag, keep_blank_values=True))
    return {"v": got.get("v", ""), "orcid": got.get("id", ""), "name": got.get("n", ""),
            "code": got.get("c", "")}


# ── 2 · il nome al posto dell'iD ─────────────────────────────────────────────

def _fold(text: Any) -> List[str]:
    plain = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode()
    out, word = [], []
    for ch in plain.lower():
        if ch.isalnum():
            word.append(ch)
        elif word:
            out.append("".join(word))
            word = []
    if word:
        out.append("".join(word))
    return out


def matches(who: str, name: str) -> bool:
    """Tutte le parole scritte stanno, intere, nel nome. «rossi» trova «Mario
    Rossi»; «mario rossi» e «rossi mario» anche; «ross» no: un pezzo di parola
    allargherebbe il gruppo su cui si prova la password."""
    asked, have = _fold(who), _fold(name)
    return bool(asked) and all(w in have for w in asked)


#: Quante persone al più si provano con una password sola. Oltre, il nome è
#: troppo comune: si chiede di scrivere anche il nome di battesimo.
MAX_CANDIDATES = 6


def candidates(who: str, register: Dict[str, Any]) -> List[str]:
    """Gli iD delle persone del registro che `who` nomina. Un iD scritto
    per intero vale per sé."""
    from .accredited import check_digit_ok, normalize
    key = normalize(who) or ""
    if check_digit_ok(key):
        return [key]
    out = []
    for orcid, person in sorted(register.items()):
        if getattr(person, "corrected_to", None):
            continue
        if matches(who, getattr(person, "name", "")):
            out.append(orcid)
    return out


#: La frase di un ingresso che non riesce, uguale per un nome che non c'è, un
#: iD sbagliato e una password sbagliata (E.D.: senza dire se quella persona
#: esista).
NOT_RIGHT = ("the name or iD, or the password, is not right. If your surname is shared on this "
             "node, write your first name and surname")


class _Throttle:
    """Dieci ingressi sbagliati con le stesse parole in quindici minuti
    fermano quelle parole per il resto del quarto d'ora. In memoria: un nodo
    che riparte riparte da zero, e Keycloak ha comunque la sua protezione per
    ciascun account."""

    LIMIT, WINDOW = 10, 900

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._fails: Dict[str, List[float]] = {}

    def _key(self, who: str) -> str:
        return " ".join(sorted(_fold(who))) or str(who or "").strip().lower()

    def blocked(self, who: str, now: Optional[float] = None) -> bool:
        now = time.time() if now is None else now
        with self._lock:
            got = [t for t in self._fails.get(self._key(who), []) if now - t < self.WINDOW]
            self._fails[self._key(who)] = got
            return len(got) >= self.LIMIT

    def fail(self, who: str, now: Optional[float] = None) -> None:
        with self._lock:
            self._fails.setdefault(self._key(who), []).append(time.time() if now is None else now)

    def clear(self, who: str) -> None:
        with self._lock:
            self._fails.pop(self._key(who), None)


THROTTLE = _Throttle()


class SignIn:
    """La concessione diretta di Keycloak, per il nodo. Il client è quello
    riservato del nodo (`EM_FIELD_SIGNIN_CLIENT_ID`/`_SECRET`; il compose di
    sviluppo ci passa `DEV_CLIENT_ID` e `DEV_CLIENT_SECRET`), l'indirizzo
    quello interno del realm (`EM_KC_ADMIN_URL`, `EM_KC_REALM`)."""

    def __init__(self, environ: Optional[Dict[str, str]] = None, *, opener=None) -> None:
        env = _env(environ)
        self.base = (env.get("EM_KC_ADMIN_URL") or "").rstrip("/")
        self.realm = env.get("EM_KC_REALM") or ""
        self.client_id = (env.get("EM_FIELD_SIGNIN_CLIENT_ID") or "").strip()
        self.client_secret = env.get("EM_FIELD_SIGNIN_CLIENT_SECRET") or ""
        from . import keycloak_admin
        self._kc = keycloak_admin.KeycloakAdmin(environ, opener=opener)

    def configured(self) -> bool:
        return bool(self.base and self.realm and self.client_id)

    def why_not(self) -> str:
        return ("this node cannot let people in by name yet: it needs EM_FIELD_SIGNIN_CLIENT_ID "
                "(and EM_FIELD_SIGNIN_CLIENT_SECRET for a confidential client), EM_KC_ADMIN_URL "
                "and EM_KC_REALM. Sign in with your iD meanwhile, and tell the manager of this node")

    def _token(self, form: Dict[str, str]) -> Tuple[int, Dict[str, Any]]:
        url = f"{self.base}/realms/{self.realm}/protocol/openid-connect/token"
        body = {"client_id": self.client_id, **form}
        if self.client_secret:
            body["client_secret"] = self.client_secret
        status, payload = self._kc._request("POST", url, form=body)
        return status, dict(payload or {})

    def grant(self, username: str, password: str) -> Tuple[int, Dict[str, Any]]:
        return self._token({"grant_type": "password", "username": username,
                            "password": password, "scope": "openid"})

    def refresh(self, refresh_token: str) -> Tuple[int, Dict[str, Any]]:
        return self._token({"grant_type": "refresh_token", "refresh_token": refresh_token})


def signin(environ: Optional[Dict[str, str]] = None) -> SignIn:
    return SignIn(environ)


def must_choose(payload: Dict[str, Any]) -> bool:
    """Keycloak dice «Account is not fully set up» DOPO aver controllato la
    password, quando l'account ha un'azione da fare (la password temporanea del
    gestore): la password scritta era giusta, e va cambiata."""
    return "not fully set up" in str(payload.get("error_description") or "").lower()


def tokens_out(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Del token di Keycloak, quello che serve a chi entra."""
    return {k: payload.get(k) for k in ("access_token", "refresh_token", "expires_in",
                                        "refresh_expires_in", "token_type")
            if payload.get(k) is not None}
