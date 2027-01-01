"""Il biglietto d'ingresso: aprire in EMStudio una stanza in cui sei già dentro.

Chi guarda la pagina di una stanza è già entrato con la sua identità. Cliccare
«Apri con EMStudio» e rifare tutto il login da capo, nell'applicazione, è un
attrito che non racconta niente a nessuno — e la tentazione, in quel punto, è
sempre la stessa: mettere il token nel link. Il token nel link finisce nella
cronologia del browser, nei log del proxy, negli appunti di chi copia
l'indirizzo per mandarlo a un collega, e vale per tutte le stanze.

Il biglietto è l'alternativa: **un segreto che vale una volta sola, per una
stanza sola, per un minuto**, e che non è una credenziale — da solo non apre
niente, perché va scambiato sul nodo che l'ha emesso con una chiamata che il
nodo registra. La forma è quella che questa casa usa già per gli inviti
(`app/invites.py`): si conserva solo l'IMPRONTA del segreto, mai il segreto.

## Perché non un JWT firmato dal nodo

La strada ovvia — il nodo firma un token con la sua chiave — qui costa più di
quello che rende. La chiave del nodo (`EM_NODE_KEY_FILE`, `transfer.node_key`)
è **Ed25519**, mentre `auth.ALLOWED_ALGORITHMS` accetta solo RS\* ed ES\*: per
farla accettare bisognerebbe mettere le mani nella funzione che porta la
guardia contro la confusione di algoritmo (`alg: none`, HMAC-confusion), cioè
nel punto del codice dove un errore si paga più caro che altrove. E il token
exchange di Keycloak (RFC 8693) vuole un client confidenziale configurato su
ogni nodo, compresi quelli di campo che montano un realm minimo e stanno
offline.

Quindi: **un token opaco di sessione**, tenuto come il biglietto (impronta,
stanza, identità, scadenza), riconosciuto in un ramo suo che non può
confondersi con un token del realm — nessun algoritmo nuovo, nessuna chiave in
più nel giro JWKS, e funziona senza rete. Dura dieci minuti e non si rinnova:
quando scade, EMStudio chiede il login del nodo come ha sempre fatto.

## Che cosa NON è

Non è un modo di entrare senza identità: il biglietto lo emette solo chi ha già
un ruolo nella stanza, e porta con sé **quella** persona. Non è un invito: un
invito porta un RUOLO e lo si manda a qualcun altro, un biglietto porta
un'identità già verificata e serve a non ripetere un login. In memoria basta:
un riavvio del nodo li annulla tutti, ed è la cosa giusta.
"""

from __future__ import annotations

import hashlib
import secrets
import threading
import time
from dataclasses import dataclass
from typing import Any, Dict, Optional

#: un biglietto vive un minuto: il tempo di un clic, non di una pausa caffè
TICKET_TTL_SECONDS = 60
#: la sessione che se ne ottiene dura dieci minuti e non si rinnova
SESSION_TTL_SECONDS = 600
#: IL BIGLIETTO DEL COLLEGAMENTO (1 gennaio 2027) vive trenta secondi: fra la
#: `POST …/ws-ticket` e l'apertura del socket passa una riga di codice della
#: pagina, non un clic umano. Trenta secondi bastano anche a una rete di campo
#: lenta e a un ritentativo dopo un primo errore, e restano meno di un minuto,
#: cioè meno di quanto vale il biglietto d'ingresso, che apre di più.
WS_TICKET_TTL_SECONDS = 30


class TicketRefused(Exception):
    """Il biglietto non vale. `status` è quello che il nodo risponde.

    **Mai 404**: EMStudio legge 404/405/501 come «questo nodo non conosce i
    biglietti» e passa al login senza dire altro, il che per un biglietto
    scaduto sarebbe una bugia. Scaduto, già usato o sconosciuto sono tutti
    **410** — tre strade che portano allo stesso posto, e distinguerle a voce
    alta direbbe a chi tira a indovinare quali biglietti sono esistiti.
    """

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


def _digest(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


@dataclass
class _Ticket:
    digest: str
    room_id: str
    orcid: Optional[str]
    name: str
    expires_at: float
    used: bool = False
    #: LE PRETESE INTERE della persona, per il biglietto del collegamento: la
    #: porta del socket le legge come se le avesse verificate lei, `exp`
    #: compreso (la regola del 4401 non cambia). None per il biglietto
    #: d'ingresso, che porta solo orcid e nome.
    claims: Optional[Dict[str, Any]] = None


@dataclass
class _Session:
    digest: str
    room_id: str
    orcid: Optional[str]
    name: str
    expires_at: float


class Tickets:
    """I biglietti di questo nodo. Un solo riscatto per biglietto, garantito
    dal lucchetto: due riscatti insieme, uno solo vince."""

    def __init__(self, ttl_seconds: int = TICKET_TTL_SECONDS) -> None:
        self.ttl = ttl_seconds
        self._by_digest: Dict[str, _Ticket] = {}
        self._lock = threading.Lock()

    def mint(self, room_id: str, orcid: Optional[str], name: str = "",
             claims: Optional[Dict[str, Any]] = None) -> str:
        secret = secrets.token_urlsafe(32)
        ticket = _Ticket(digest=_digest(secret), room_id=room_id, orcid=orcid,
                         name=name, expires_at=time.time() + self.ttl,
                         claims=dict(claims) if claims is not None else None)
        with self._lock:
            self._scadenze()
            self._by_digest[ticket.digest] = ticket
        return secret

    def redeem(self, secret: str, room_id: str) -> _Ticket:
        digest = _digest(str(secret or ""))
        with self._lock:
            ticket = self._by_digest.get(digest)
            if ticket is None or ticket.used or ticket.expires_at <= time.time():
                raise TicketRefused(410, "this ticket is expired, already used "
                                         "or unknown: sign in to the node")
            if ticket.room_id != room_id:
                # NON lo consumiamo: un biglietto buono speso sulla stanza
                # sbagliata è un errore del chiamante, e bruciarlo gli
                # toglierebbe anche il tentativo giusto
                raise TicketRefused(403, "this ticket is for another room")
            ticket.used = True
            return ticket

    def _scadenze(self) -> None:
        now = time.time()
        for digest in [d for d, t in self._by_digest.items()
                       if t.expires_at <= now or t.used]:
            self._by_digest.pop(digest, None)


class Sessions:
    """I token di sessione del nodo nati da un biglietto."""

    def __init__(self, ttl_seconds: int = SESSION_TTL_SECONDS) -> None:
        self.ttl = ttl_seconds
        self._by_digest: Dict[str, _Session] = {}
        self._lock = threading.Lock()

    def mint(self, room_id: str, orcid: Optional[str], name: str = "") -> str:
        token = "emh_" + secrets.token_urlsafe(32)
        session = _Session(digest=_digest(token), room_id=room_id, orcid=orcid,
                           name=name, expires_at=time.time() + self.ttl)
        with self._lock:
            self._scadenze()
            self._by_digest[session.digest] = session
        return token

    def claims(self, token: str) -> Optional[Dict[str, Any]]:
        """Le pretese di questo token, nella forma che il resto del nodo legge
        — o `None` se non è uno dei nostri. Il prefisso `emh_` evita perfino di
        calcolare un'impronta per i token del realm, che non ce l'hanno."""
        raw = str(token or "")
        if not raw.startswith("emh_"):
            return None
        with self._lock:
            session = self._by_digest.get(_digest(raw))
            if session is None or session.expires_at <= time.time():
                return None
            return {"orcid": session.orcid, "name": session.name,
                    # la stanza per cui vale, letta dalla porta del socket e
                    # dalle rotte REST: un biglietto non è una chiave del nodo
                    "em_room": session.room_id,
                    # `auth_mode` onesto in `/v1/whoami`
                    "em_auth": "handoff",
                    "exp": int(session.expires_at)}

    def _scadenze(self) -> None:
        now = time.time()
        for digest in [d for d, s in self._by_digest.items()
                       if s.expires_at <= now]:
            self._by_digest.pop(digest, None)


#: uno per processo, come gli altri registri in memoria di questo nodo
TICKETS = Tickets()
SESSIONS = Sessions()
#: IL BIGLIETTO DEL COLLEGAMENTO (1 gennaio 2027): la stessa forma, un
#: REGISTRO A PARTE. Il biglietto d'ingresso apre una sessione; questo apre
#: un collegamento e basta. Tenuti insieme, un biglietto del collegamento
#: riscattato su `/v1/handoff/redeem` diventerebbe un token di dieci minuti,
#: e uno d'ingresso aprirebbe un socket senza passare dal riscatto. Due
#: registri, e nessuno dei due conosce i biglietti dell'altro. Vedi
#: `app/ws.py`, `_authenticate`, e `POST /v1/rooms/{id}/ws-ticket`.
WS_TICKETS = Tickets(ttl_seconds=WS_TICKET_TTL_SECONDS)
