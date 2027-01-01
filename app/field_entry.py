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
scrivere anche il nome.

*Fino al 1 gennaio 2027* un nome che non corrispondeva a nessuno rispondeva con
la stessa frase, lo stesso codice e circa lo stesso tempo di una password
sbagliata (una prova a vuoto su Keycloak), per tacere chi fosse iscritto.
**Cambiato il 1 gennaio 2027** (E.D., 12:44, domanda C1 dello studio «chi sono
e dove lavoro»): su un nodo da campo la rete è quella del cantiere e i nomi
stanno già sulle cartoline, e tacere costava a chi entra la sola cosa che gli
serve sapere — a chi chiedere. Keycloak risponde uguale nei due casi, quindi la
distinzione la fa il nodo sul SUO registro delle persone, prima e dopo aver
provato la password. Quattro esiti, ciascuno con una frase in italiano e in
inglese e un codice per le macchine (`reason`), oltre alle chiavi e agli stati
di prima:

- `not_listed` (401): nessuno del registro porta quel nome (o quell'iD);
- `wrong_password` (401): è in elenco, e la password è un'altra;
- `first_time` (401): è in elenco e qui non ha ancora una password; dice se lo
  aspetta un codice d'iscrizione (`card_code`: la cartolina) o se la prima
  password la dà il gestore;
- `must_choose` (409): la password era quella provvisoria del gestore, come
  prima.

E due che c'erano già: `same_name` (409, scrivi anche il nome) e `too_many`
(429, l'attesa qui sotto). Con due omonimi vale la regola di prima: nessun
elenco di nomi, nessun iD a schermo; se uno dei due ha una password e l'altro
no, l'esito è `wrong_password` (non si sa chi dei due scrive).

Il token si chiede a Keycloak con il client riservato del nodo (`em-server`,
che sul nodo da campo ha il suo segreto `DEV_CLIENT_SECRET` e la concessione
diretta già accesa), quindi il realm dei nodi già montati non cambia. Il
rinnovo passa dal nodo per la stessa ragione (`/v1/field-sign-in/refresh`).
**Dal 1 gennaio 2027** (E.D., 18:11) il rinnovo vale su ogni nodo che dà
password sue, non più sul solo nodo da campo: il nodo apre una sessione col suo
client anche dopo un cambio di password (`POST /v1/me/password`), sul nodo
personale e per un utente di collaudo su un istituzionale. La regola è quella
che già decide chi riceve una password qui (`node_kind.gives_field_passwords`,
più gli utenti di collaudo); dove il nodo password sue non ne dà resta chiuso.

## 3 · IL MINIMO DELLA PASSWORD SU UN NODO DA CAMPO, DICHIARATO

Quattro caratteri su un nodo che si dichiara da campo (`EM_NODE_KIND=field`),
otto altrove. Il nodo lo DICHIARA: una firma vale quanto la porta da cui è
entrata. Il blocco `sign_in` sta nella carta del nodo (`GET /v1/node`), nel
preflight, in `GET /v1/auth-config`, e viaggia nella ricevuta del gemellaggio,
così l'istituzionale tiene, per ogni campo, con che regime d'accesso firmano
le persone di lì.

## 4 · DOPO CINQUE PROVE SBAGLIATE, L'ATTESA CHE CRESCE (E.D., 1 gen 2027)

Fino al 1 gennaio dieci ingressi sbagliati con le STESSE PAROLE in un quarto
d'ora fermavano quelle parole per il resto del quarto d'ora. Ora l'attesa è
**per persona** (per iD del registro), dalla quinta password sbagliata: 30
secondi, poi un minuto, due, cinque, e lì resta (`_Waits.STEPS`). La risposta
dice quanti secondi mancano (`retry_after` e l'intestazione `Retry-After`); il
gestore vede il nome nel pannello «Campo» e può togliere l'attesa con un gesto
(`DELETE /v1/admin/field/waits/{orcid}`). Una password giusta azzera. Chi è
già dentro resta dentro: l'attesa non tocca le sessioni aperte né il rinnovo.
**Deciso da E.D. il 1 gennaio alle 13:38: l'attesa che cresce, mai la
chiusura** — così nessuno chiude fuori un altro per dispetto. Con due omonimi
una password sbagliata conta per tutti e due, perché il nodo non sa chi dei due
la scriveva. In memoria, come prima (il nodo gira con un solo processo): un
nodo che riparte riparte da zero, e un'ora senza errori dimentica il conto.
Un esito `first_time` non conta: non c'è una password da indovinare.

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
                "it": (f"Nodo istituzionale con {testers} utenti di collaudo: si accede con ORCID, "
                       "e soltanto gli utenti di collaudo accedono con una password del nodo, di "
                       f"almeno {FIELD_MIN_LENGTH} caratteri. Quello che firmano loro è entrato "
                       "da questa porta, non da ORCID."),
                "en": (f"Institutional node with {testers} trial users: people log in with "
                       "ORCID, and only the trial users log in with a password of the node, of "
                       f"at least {FIELD_MIN_LENGTH} characters. What they sign came in through "
                       "this door, not through ORCID.")}
    gives = node_kind.gives_field_passwords(environ)
    out = {"regime": "standard" if gives else "orcid", "min_length": n, "by_name": False,
           "it": (f"Le password di questo nodo hanno almeno {n} caratteri." if gives else
                  "Su questo nodo si accede con ORCID: non dà password sue."),
           "en": (f"Passwords on this node have at least {n} characters." if gives else
                  "On this node people log in with ORCID: it gives no passwords of its own.")}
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
            f"characters (elsewhere {STANDARD_MIN_LENGTH}), and people may log in with their "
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


# ── 2 · le frasi dell'accesso (E.D., 1 gen 2027) ──────────────────────────
#
# Prima del 1 gennaio 2027 qui c'era `NOT_RIGHT`: una frase sola per un nome
# che non c'è, un iD sbagliato e una password sbagliata. Le parole sono quelle
# della scrivania dei quattro esiti; la prima persona è di chi entra.

REASONS = ("not_listed", "wrong_password", "first_time", "must_choose", "too_many",
           "same_name")


def phrase(reason: str, who: str = "", *, managed_by: str = "", card_code: bool = False,
           seconds: int = 0, tries_left: int = 0, common: bool = False) -> Dict[str, Any]:
    """`{reason, it, en, detail}` per un esito dell'ingresso col nome. `detail`
    è la frase inglese, dove i client di prima la leggevano."""
    name = " ".join(str(who or "").split())
    if name and not any(ch.isupper() for ch in name):
        name = name.title()  # «rossi» si legge «Rossi»: la frase parla di una persona
    if reason == "not_listed":
        it = (f"Su questo nodo «{name}» manca dall'elenco. Chiedi a chi gestisce il nodo di "
              "aggiungerti.")
        en = f"«{name}» is missing from this node's list. Ask whoever manages the node to add you."
        if managed_by:
            it += f" Lo gestisce: {managed_by}."
            en += f" It is managed by: {managed_by}."
    elif reason == "wrong_password":
        it = (f"{name} è in elenco; la password è un'altra. Riprova, oppure chiedi a chi "
              "gestisce il nodo di rimetterla.")
        en = (f"{name} is on the list; the password is a different one. Try again, or ask "
              "whoever manages the node to reset it.")
        if seconds:
            it += f" Prima di riprovare aspetta {seconds} secondi."
            en += f" Wait {seconds} seconds before the next try."
        elif 0 < tries_left <= 2:
            it += (f" Dopo {'un’altra prova' if tries_left == 1 else 'altre due prove'} il "
                   "nodo ti fa aspettare qualche secondo.")
            en += (f" After {'one more try' if tries_left == 1 else 'two more tries'} the node "
                   "makes you wait a few seconds.")
    elif reason == "first_time":
        if card_code:
            it = ("È la prima volta su questo nodo: scegli ora la tua password e tienila a "
                  "mente. Ti serve il codice della cartolina.")
            en = ("First time on this node: choose your password now and remember it. You "
                  "need the code on your card.")
        else:
            it = ("È la prima volta su questo nodo: la prima password te la dà chi gestisce il "
                  "nodo, oppure un codice d'iscrizione. Chiediglielo.")
            en = ("First time on this node: your first password comes from whoever manages "
                  "the node, or from an enrolment code. Ask them for it.")
    elif reason == "must_choose":
        it = ("Il gestore ti ha dato una password provvisoria: sceglierne una tua è il "
              "prossimo passo, qui.")
        en = ("The manager gave you a temporary password: choosing your own is the next step, "
              "here.")
    elif reason == "too_many":
        it = (f"Dopo tante prove il nodo ti fa aspettare: riprova fra {seconds} secondi, oppure "
              "chiedi a chi gestisce il nodo di togliere l'attesa.")
        en = (f"After many tries the node makes you wait: try again in {seconds} seconds, or "
              "ask whoever manages the node to lift the wait.")
    elif reason == "same_name":
        if common:
            it = "Su questo nodo molte persone hanno questo nome: scrivi nome e cognome."
            en = "Many people on this node have this name: write your first name and surname."
        else:
            it = ("Questa password vale per più persone con questo nome: scrivi nome e "
                  "cognome.")
            en = ("This password is right for more than one person of that name on this node: "
                  "write your first name and surname.")
    else:
        raise ValueError(f"unknown reason {reason!r}")
    return {"reason": reason, "it": it, "en": en, "detail": en}


class _Waits:
    """L'attesa che cresce, per persona (E.D., 1 gen 2027, 13:38): le prime
    quattro password sbagliate sono libere; dalla quinta il nodo fa aspettare
    30 s, poi 1, 2, 5 minuti, e lì resta. Una password giusta, o il gestore,
    azzerano. In memoria; un'ora senza errori dimentica il conto."""

    FREE = 4
    STEPS = (30, 60, 120, 300)
    FORGET = 3600

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._rows: Dict[str, Dict[str, float]] = {}

    def _fresh(self, orcid: str, now: float) -> Optional[Dict[str, float]]:
        row = self._rows.get(orcid)
        if row and now - row["last"] >= self.FORGET and now >= row["until"]:
            self._rows.pop(orcid, None)
            return None
        return row

    def left(self, orcid: str, now: Optional[float] = None) -> int:
        """I secondi d'attesa che restano a `orcid` (0: può provare)."""
        now = time.time() if now is None else now
        with self._lock:
            row = self._fresh(orcid, now)
            if not row or now >= row["until"]:
                return 0
            return max(1, int(row["until"] - now + 0.999))

    def fail(self, orcid: str, now: Optional[float] = None) -> Tuple[int, int]:
        """Una password sbagliata per `orcid` → `(secondi d'attesa che partono
        ora, prove libere che restano)`."""
        now = time.time() if now is None else now
        with self._lock:
            row = self._fresh(orcid, now) or {"failures": 0, "until": 0.0, "last": now}
            row["failures"] = int(row["failures"]) + 1
            row["last"] = now
            # le prove che restano prima dell'attesa: dopo la quarta, una
            wait, free = 0, max(0, self.FREE + 1 - int(row["failures"]))
            if row["failures"] > self.FREE:
                wait = self.STEPS[min(int(row["failures"]) - self.FREE - 1, len(self.STEPS) - 1)]
                row["until"] = now + wait
            self._rows[orcid] = row
            return wait, free

    def clear(self, orcid: str) -> bool:
        with self._lock:
            return self._rows.pop(orcid, None) is not None

    def waiting(self, now: Optional[float] = None) -> List[Dict[str, Any]]:
        """Chi è arrivato all'attesa (cinque prove o più), per il pannello
        «Campo»: iD, prove sbagliate, secondi che restano (0 se l'attesa è
        finita e la prossima prova sbagliata ne fa partire una più lunga)."""
        now = time.time() if now is None else now
        out = []
        with self._lock:
            for orcid in list(self._rows):
                row = self._fresh(orcid, now)
                if not row or row["failures"] <= self.FREE:
                    continue
                out.append({"orcid": orcid, "failures": int(row["failures"]),
                            "seconds_left": max(0, int(row["until"] - now + 0.999))
                            if now < row["until"] else 0})
        return sorted(out, key=lambda r: (-r["seconds_left"], r["orcid"]))

    def reset(self) -> None:
        with self._lock:
            self._rows.clear()


WAITS = _Waits()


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
                "and EM_KC_REALM. Log in with your iD meanwhile, and tell the manager of this node")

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


def token_claims(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Le pretese del gettone che Keycloak ha appena dato AL NODO (rinnovo o
    concessione), lette senza controllarne la firma: la risposta arriva al nodo
    dal realm, sull'indirizzo interno (`EM_KC_ADMIN_URL`), e non passa da chi
    ha chiesto. Chi chiama manda solo il gettone di rinnovo, che Keycloak
    controlla. Vuoto se il gettone non si legge. Mai per un gettone arrivato da
    fuori: quello passa da `auth.Authenticator.verify`."""
    import jwt
    try:
        claims = jwt.decode(str(payload.get("access_token") or ""),
                            options={"verify_signature": False})
    except Exception:
        return {}
    return claims if isinstance(claims, dict) else {}


def tokens_out(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Del token di Keycloak, quello che serve a chi entra."""
    return {k: payload.get(k) for k in ("access_token", "refresh_token", "expires_in",
                                        "refresh_expires_in", "token_type")
            if payload.get(k) is not None}
