"""The relay: `/v1/rooms/{id}/ws` — StratiGraph Server as "just another host".

It speaks **the wire that already exists** (ADR-002: `snapshot`, `op`,
`host_info`, `select`, `command`). That is the whole trick of this step: when
EMStudio points at an StratiGraph Server it does not need a new protocol, because the
relay is a host that happens to have several clients instead of one.

**WIRE 2 · the body travels nested.** The envelope is `{v, type, source,
graph_id?}` and everything type-specific is inside `payload` — see `wire.py` for
the bug that taught us why. The consequence here is the important one: for an
`op` the relay treats the payload as **opaque**. It stamps the author, it dates
it, it hands it to the library and it forwards it verbatim. It never reaches
into it for a field, so no word of the body can ever collide with a word of the
wire again (an edge's `source` used to be eaten by the envelope's).

What the relay does with an operation is **apply it through s3Dgraphy and pass it
on**. It does not transform, order or reconcile anything: the CRDT of P4.1
converges whatever the order, which is precisely why a *relay* is enough and an
operational-transform server is not needed. If this file ever grows a merge rule,
the rule is in the wrong repository.

Authentication: the connection carries a token, verified with the same
`app/auth.py` the HTTP routes use. The **author of every operation is the token's
identity**, never what the client wrote in the message — an author a client can
declare is an author anybody can borrow, and P4.1b made the stamp the thing the
merge trusts.
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from typing import Any, Dict, Optional, Tuple

from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect

from . import access
from .access import (Acl, Groups, Role, acl_store_from_env,
                     group_store_from_env)
from .auth import authenticator
from .identity import identity_of, signature_auth
from . import keeping
from . import holds as holds_module
from . import numbers as numbers_module
from . import presence
from .rooms import RoomInTrash, RoomRegistry, RoomUnreadable, now_iso
from .store import store_from_env
from .wire import WIRE, WireError, envelope, read

log = logging.getLogger("stratigraph.ws")

#: This process's rooms and the store behind them. Built at import so a
#: misconfigured store fails when the process starts, not at the first join.
SNAPSHOT_STORE = store_from_env()
ROOMS = RoomRegistry(SNAPSHOT_STORE)

#: Who may do what, per room. A separate store from the snapshots on purpose:
#: the access list is operational and the study is scientific, and putting the
#: ACL inside the em.json would ship an access-control list with the record of
#: what was found (see `access.py`).
ACL_STORE = acl_store_from_env()

#: …and the registry of WHO IS IN WHICH GROUP. Separate from the ACLs because it
#: is instance-wide: a group is a set of people, and the rooms grant roles to the
#: name rather than to six ORCIDs each.
GROUP_STORE = group_store_from_env()


def groups() -> Groups:
    """The group registry, resolved when asked (see `main.rooms()` for why the
    import-time binding is a trap this codebase has already fallen into)."""
    return Groups(GROUP_STORE)

#: The wire version lives in `wire.py` now — one definition for every speaker in
#: this process, so a bump cannot be half-applied.

#: What this host calls itself in `host_info` — a client shows it in its footer.
HOST_TOOL = "StratiGraph Server (relay)"

#: The verbs that CHANGE something and therefore need `editor` or better.
#: `select` and `ack` are not here and must not be: awareness is not writing,
#: and a viewer whose cursor nobody could see would be a ghost in the room.
#: `request_snapshot` is a read — asking for the document again is what a
#: viewer does when it loses its place.
#: `layout` too (23 Oct 2026): moving a node changes what everybody in the
#: room sees, so a viewer does not move things.
_WRITING_VERBS = frozenset({"op", "request_save", "command", "layout"})

# ── LE POSIZIONI (23 ott 2026) ───────────────────────────────────────────────
#
# Un frame `layout` è `{space, positions, whole?, swimlanes?, canvas?, folded?}`,
# con il grafo nella busta come per un'op. `space` vuoto è la Matrix
# (`layout.positions`), un id di gruppo è l'interno di quel gruppo
# (`layout.group_spaces`). `folded` (23 ott 2026, E.D.: tutto condiviso) è
# `{id del gruppo: chiuso?}`: aprire un gruppo lo apre a tutti; un frame può
# portare solo quello. Non passa da s3Dgraphy: vedi `Room.apply_layout`.

#: lo spazio che vuol dire «la Matrix»: un gruppo con id vuoto non esiste
MATRIX_SPACE = ""
#: il frame più grande che il relay accetta, in byte del corpo. Una Matrix
#: intera di 1845 nodi («Ricalcola layout») è circa 150 KB: il quadruplo basta.
LAYOUT_FRAME_MAX_BYTES = 640 * 1024
#: quanti frame `layout` una connessione può mandare in una finestra. EMStudio
#: ne manda uno al rilascio di un trascinamento (non a ogni movimento) e uno per
#: spazio cambiato; un «Layout» che ridispone tutti i gruppi ne manda uno per
#: gruppo, quindi la soglia è larga: ferma un client impazzito, non un gesto.
LAYOUT_FRAMES_PER_WINDOW = 240
LAYOUT_WINDOW_SECONDS = 10.0

#: I verbi per cui un token SCADUTO chiude la sessione. Le scritture, e la
#: lettura del documento intero: una stanza sotto embargo non si rilegge con
#: una firma che il realm non garantisce più. Non il battito (`still_here`) né
#: la selezione: sono presenza, non contenuto, e chiudere un EMStudio fermo da
#: un quarto d'ora per un battito sarebbe punire l'assenza di lavoro.
_LAPSE_CHECKED = _WRITING_VERBS | {"request_snapshot"}

#: Cosa legge chi ha il token scaduto. Una frase, e poi la porta si chiude con
#: 4401: la stessa parola del join rifiutato, perché il rimedio è lo stesso —
#: un token nuovo, e rientrare.
TOKEN_LAPSED = ("your token has expired: this session is closed, renew the "
                "token and join again")


class TokenLapsed(Exception):
    """Il token della connessione è scaduto: il ciclo chiude con 4401."""


def _lapsed(member, *, now: Optional[float] = None) -> bool:
    """Il token con cui questo membro è entrato è scaduto?

    Un confronto fra due numeri: misurato, non costa niente accanto alla
    rilettura dell'ACL che il cancello fa già (`_role_now`). Il modo sviluppo
    non ha token, quindi non scade.
    """
    exp = getattr(member, "token_exp", None)
    if exp is None or member.dev_mode:
        return False
    return (time.time() if now is None else now) >= float(exp)


# ── «APRI CON EMSTUDIO» DURA FINCHÉ SI LAVORA (1 gennaio 2027) ───────────────
#
# La sessione nata dal biglietto d'ingresso (`handoff_tickets.Sessions`) durava
# dieci minuti e non si rinnovava: chi entrava così si vedeva «accesso scaduto
# · rientra» mentre lavorava. Deciso da E.D. il 30 dicembre: il nodo la rinnova
# finché la persona è collegata alla stanza e ha ancora il ruolo, con un tetto
# di otto ore dall'ingresso (`handoff_tickets.SESSION_MAX_SECONDS`).
#
# Il rinnovo sta QUI, alla porta, perché è l'unico posto del nodo che sa tutte e
# due le cose nello stesso momento: che la persona c'è (un frame è appena
# arrivato dall'applicazione, il battito basta) e con che ruolo (`_role_now`,
# la stessa rilettura dell'ACL del cancello delle scritture). Il registro delle
# sessioni sa solo il come: un passo di dieci minuti, mai oltre il tetto, mai
# su una sessione già scaduta.


def _trial_at_the_door() -> Dict[str, Any]:
    """Il blocco `trial` della carta; una lettura caduta non ferma la porta."""
    from . import trial
    try:
        return trial.card()
    except Exception:  # noqa: BLE001 — la porta della stanza non cade per un avviso
        return {"on": True, "count": None}


def _session_at_the_door(member) -> Optional[Dict[str, Any]]:
    """`host_info.session`: il passo e il tetto, o None per un token del realm."""
    if not member.session_id:
        return None
    from . import handoff_tickets as biglietti
    left = None
    if member.token_exp is not None:
        left = max(0, int(float(member.token_exp) - time.time()))
    return {"renews": True, "step": biglietti.SESSION_TTL_SECONDS,
            "until": (int(member.session_until)
                      if member.session_until is not None else None),
            "expires_in": left}


async def _renew_session(room, member, websocket) -> None:
    """Un passo per la sessione di «Apri con…», se serve e se si può.

    Serve quando le restano meno di `SESSION_RENEW_WHEN_LEFT` secondi; prima
    non costa niente (un confronto fra due numeri). Si può quando la persona
    ha ancora un ruolo nella stanza, riletto adesso: un ruolo tolto mentre
    lavora non riceve il passo successivo, e alla scadenza la porta si chiude
    con la regola del 4401 di sempre. La sessione già scaduta non si riapre
    (`Sessions.renew` torna None), e al tetto non si va oltre.

    Dopo un passo, la pagina riceve `session_renewed` con la nuova scadenza:
    EMStudio calcola la vita del token da `expires_in`, e senza questa parola
    direbbe «accesso scaduto» col suo orologio anche con la sessione viva.
    """
    if not member.session_id or member.token_exp is None or member.dev_mode:
        return
    from . import handoff_tickets as biglietti
    now = time.time()
    exp = float(member.token_exp)
    if exp <= now:
        return
    if exp - now > biglietti.SESSION_RENEW_WHEN_LEFT:
        return
    if member.session_until is not None and exp >= float(member.session_until):
        return                                  # al tetto: niente più passi
    if _role_now(room, member) is None:
        return
    renewed = biglietti.SESSIONS.renew(member.session_id, room.room_id, now=now)
    if renewed is None or renewed <= exp:
        # già al tetto, o scaduta sotto di noi: la scadenza che la porta
        # conosce resta quella, e la regola del 4401 farà il resto
        if renewed is not None:
            member.token_exp = renewed
        return
    member.token_exp = renewed
    await _send(websocket, envelope("session_renewed", {
        "expires_in": max(0, int(renewed - now)),
        "until": (int(member.session_until)
                  if member.session_until is not None else None),
    }, source="em-server"))


# ── LA RETE, E CHI LA STENDE ─────────────────────────────────────────────────
#
# `room.snapshot` si chiama da questo modulo e da nessun altro
# (`tests/test_write_paths.py`), quindi l'ATTO sta qui e la POLITICA sta in
# `app/keeping.py`. Il temporizzatore chiede; questa funzione sa dove si scrive.


async def _keep(room, why: str, *, asked: bool = False):
    """Scrivere la stanza, sotto il suo lock, e dirlo a chi c'è dentro.

    **Il lock non è una precauzione generica**: `apply_from_connector` tiene
    quello stesso lock per un lotto intero, perché «uno snapshot preso fra due
    operazioni di un delta sarebbe un grafo che nessuno ha scritto». Prendendolo
    anche qui, il salvataggio differito non può cadere in mezzo a un lotto: al
    massimo aspetta che finisca.

    `asked=True` quando è un `request_save`, e cambia due cose — **trovato
    rompendo `test_6c`, che è il motivo per cui il parametro esiste invece di
    una condizione sola**:

    * si scrive **anche se non c'è niente di nuovo**. Chi chiede vuole il file
      sul disco adesso, non un giudizio del server su quanto sia utile;
    * si risponde **sempre**. Il differito che salta un giro può tacere, perché
      nessuno lo stava aspettando; un client che ha chiesto sta aspettando, e il
      silenzio è la peggiore delle risposte possibili.
    """
    async with room.lock:
        if not room.unsaved and not asked:
            # Qualcun altro ha salvato mentre questo compito aspettava il lock.
            # Non è una corsa persa: è la corsa vinta da chi doveva vincerla.
            return None
        # ── DURARE E COMPATTARE SONO DUE COSE, E LA RETE NE FA UNA SOLA ──────
        #
        # `gc=False` quando non l'ha chiesto nessuno, e la ragione è misurata.
        # `gc_watermark()` è il minimo dei watermark dei connessi, e quei
        # watermark **li muove `_fanout` quando SPEDISCE**, non l'`ack` quando
        # il client conferma (ws.py, in fondo: `member.watermark = body["ts"]`
        # dentro il ciclo di invio). Quindi il watermark misura la CONSEGNA,
        # non l'applicazione.
        #
        # Finché si compattava solo quando un client lo chiedeva, era una sua
        # decisione. Una rete che scatta ogni 64 operazioni o ogni due secondi
        # renderebbe quella compattazione continua, e la finestra in cui il
        # bookkeeping di un client lento viene buttato mentre lui non l'ha
        # ancora applicato si allargherebbe di parecchio — **senza che nessuno
        # l'abbia chiesto**, che è esattamente il difetto che questa notte sta
        # riparando dall'altro lato.
        #
        # Quindi la rete tiene, e basta. Compattare resta un atto di chi sa
        # cosa sta facendo: `request_save`.
        info = room.snapshot(SNAPSHOT_STORE, gc=asked)
    info["why"] = why
    await _fanout(room, envelope("snapshot_written", info, source="em-server"))
    return info


#: Uno per processo, come le stanze.
KEEPER = keeping.Keeper(_keep)


async def keep_before_trash(room):
    """Il salvataggio di una stanza che va nel cestino (6 nov 2026): quello che
    non era ancora scritto va con lei. Passa da `_keep`, sotto il suo lock."""
    return await _keep(room, "trash")


# ── IL RIFIUTO, E PERCHÉ È DEL SERVER ────────────────────────────────────────
#
# `host_info` annuncia `compacted_upto` da P4.3, con la regola scritta accanto:
# un client la cui base è più vecchia di quel punto non deve rigiocare la
# propria storia, deve risincronizzarsi.
#
# **Era annunciata, e decideva il client.** Finché il registro moriva al riavvio
# era innocuo: non c'era niente da rigiocare. Con un registro che dura non basta
# più, perché il danno cambia specie.
#
# IL DANNO, preciso: `em.compact` butta gli archi rimossi il cui tombstone è più
# vecchio del watermark (`crdt.py::compact_section`). Un vecchio `add_edge`
# rigiocato dopo quella pulizia **resuscita un arco cancellato**, perché il
# tombstone che l'avrebbe rifiutato non c'è più. Il grafo tornerebbe a dire che
# due unità sono in rapporto quando qualcuno aveva stabilito che non lo sono —
# e non è lavoro perso, è un'affermazione falsa in un dato archeologico.
#
# È la stessa forma di `ws.py:387`, la riga che dichiarava che la persistenza
# era del client e non verificava che il client la chiedesse, e che è costata la
# scheda del 25 settembre. **Una regola annunciata a chi sta dall'altra parte
# non è una regola, è una speranza.** Stavolta il controllo sta da questa parte.

#: Perché un replay è stato negato. Parole e non codici: chi le legge è una
#: persona che guarda un log, e «too_old» non spiega niente a nessuno.
REPLAY_UNSAFE = "unsafe"
REPLAY_INCOMPLETE = "incomplete"


def _replay_plan(room, since: Optional[str]) -> Dict[str, Any]:
    """Se questo cursore può ricevere una riproduzione, e se no perché.

    Tre esiti, e nessuno è un silenzio:

    * **nessun cursore** — non è un rifiuto: lo snapshot appena mandato È tutto
      il documento, e riprodurci sopra riapplicherebbe quello che c'è già;
    * **`unsafe`** — il cursore è più vecchio del punto di compattazione. Le
      operazioni ci sarebbero anche, ma rigiocarle può resuscitare qualcosa che
      qualcuno aveva cancellato;
    * **`incomplete`** — il registro non arriva così indietro. Una riproduzione
      parziale è **peggio del niente**: il client crederebbe di essere
      allineato, e non lo sarebbe.

    In tutti e tre i casi il documento intero è già partito con lo snapshot, che
    è il motivo per cui negare la riproduzione non lascia nessuno a mani vuote.
    """
    if not since:
        return {"granted": False, "since": None, "reason": "no cursor",
                "detail": "the snapshot you were just sent is the whole "
                          "document; there is nothing to replay on top of it"}
    if room.compacted_upto and since < room.compacted_upto:
        return {"granted": False, "since": since, "reason": REPLAY_UNSAFE,
                "compacted_upto": room.compacted_upto,
                **_two_memories(room, room.replay_reaches()),
                "detail": f"your cursor {since} is older than this room's "
                          f"compaction point {room.compacted_upto}: replaying "
                          f"from there could re-assert something already "
                          f"settled and forgotten here. Use the snapshot you "
                          f"were just sent."}
    reaches = room.replay_reaches()
    if reaches and since < reaches:
        return {"granted": False, "since": since, "reason": REPLAY_INCOMPLETE,
                "reaches_back_to": reaches,
                **_two_memories(room, reaches),
                "detail": f"this room's log only reaches back to {reaches}, "
                          f"and your cursor is {since}: a partial replay would "
                          f"leave you believing you are caught up. Use the "
                          f"snapshot you were just sent."}
    return {"granted": True, "since": since,
            "reaches_back_to": reaches, "compacted_upto": room.compacted_upto,
            **_two_memories(room, reaches)}


def _two_memories(room, reaches: Optional[str]) -> Dict[str, Any]:
    """**Rigiocabile** e **leggibile**: due usi dello stesso file, e il confine.

    La ritenzione del registro è più lunga della finestra di compattazione — di
    proposito, perché dipendono da cose diverse: la prima è una politica di
    `app/oplog.py`, la seconda è il minimo dei watermark dei connessi. Quindi
    esiste una parte di registro **più vecchia di `compacted_upto`**, e la
    domanda giusta è a cosa serve.

    Non a rigiocare: rigiocarla è precisamente ciò che resusciterebbe un arco.

    A **leggere**. Chi ha fatto cosa, quando, in che ordine — che per un dato
    archeologico non è contabilità, è il verbale di un disaccordo
    interpretativo. È quello che serve al cruscotto della stanza e a «cosa è
    cambiato da quando non guardavo», e nessuna delle due riapplica niente.

    Due nomi perché sono due cose: una si può applicare, l'altra si può solo
    raccontare. Chiamarle allo stesso modo sarebbe l'invito a rigiocare la
    seconda.
    """
    piu_vecchio = reaches
    rigiocabile = piu_vecchio
    if room.compacted_upto and (not piu_vecchio
                                or room.compacted_upto > piu_vecchio):
        rigiocabile = room.compacted_upto
    return {"replayable_from": rigiocabile, "readable_from": piu_vecchio}


def _keeping_info(room) -> dict:
    """Cosa il relay dice di sé a chi entra: se tiene lui la stanza, e con quali
    soglie. **I numeri viaggiano** perché un client che li conosce può decidere
    con cognizione — e perché una soglia che nessuno può leggere è una politica
    segreta."""
    return {"host_keeps": KEEPER.covers(room),
            "after_ops": KEEPER.after_ops,
            "after_quiet_seconds": KEEPER.after_quiet,
            **room.keeping()}

ws_router = APIRouter(prefix="/v1")


def _identity(claims: Dict[str, Any]) -> Optional[str]:
    """The author to stamp operations with, out of the token's claims.

    The order is ONE, decided in `app/identity.py` (ORCID first, in all its
    spellings; then the realm's preferred username, then the subject) and
    shared with every HTTP endpoint and with StratiField. In dev mode there is
    no token and therefore no author — and the honest answer is None, which the
    stamp treats as "unknown" rather than inventing somebody.
    """
    if claims.get("em_dev_mode"):
        return None
    return identity_of(claims)


def load_acl(room_id: str) -> Acl:
    """This room's access list, read from the store every time it is asked.

    Not cached: a grant or a revocation must take effect at the next door, and a
    cache would need an invalidation channel between REST and the relay for no
    gain — an ACL is read once per join and once per management call.
    """
    return Acl.from_dict(ACL_STORE.get(room_id))


def save_acl(room_id: str, acl: Acl) -> None:
    ACL_STORE.put(room_id, acl.as_dict())


def authorize(room, author: Optional[str], *, dev_mode: bool = False
              ) -> Optional[Role]:
    """The role this person has in this room, or None for "not a member".

    **Dev mode is `owner`, and that is not a loophole — it is the truth.** When
    no OIDC is configured there are no identities: every connection is the same
    anonymous nobody, `/v1/health` says `dev-no-auth`, and the door is already
    open by construction. Resolving roles against an identity that does not
    exist would be theatre — a lock drawn on a door with no wall. So a laptop
    run gets the role that lets it do everything, exactly as before this module
    existed, and authorisation begins the moment authentication does.

    Il bootstrap qui sotto è anche il modo in cui si diventa proprietari di una
    stanza entrando per nome (decisione del 3 ottobre 2026: «una stanza in cui
    sei entrato la trovi fra «Le tue»»). Chi POSSA farlo non si decide qui: lo
    decide la politica di creazione del nodo, chiesta alla porta prima di
    arrivare fin qui — `people.may_create`, la stessa domanda di
    `POST /v1/rooms`. Fino al 9 dicembre 2026 questa porta non la chiedeva, e
    chiunque avesse un token valido poteva prendersi un id non ancora nato
    (prova PT30).

    Also the place the **owner bootstrap** happens, and it happens once: a room
    whose study names nobody has no one who can grant access to it, so the first
    signed-in person through the door becomes the owner. It is written **in the
    study's header** (that is where an owner belongs — it travels with the file)
    *and* in the ACL (that is what this server reads at the next join), because
    a bootstrap recorded in only one of the two is a bootstrap that disappears
    the first time the other is restored.
    """
    if dev_mode:
        return Role.OWNER
    acl = load_acl(room.room_id)
    if acl.owner is None:
        declared = access.owner_from_document(room.document)
        if declared:
            acl.owner = declared
            save_acl(room.room_id, acl)
        elif author:
            # nobody owns this room yet: the first authenticated arrival does
            if access.claim_owner(room.document, author):
                acl.owner = access.owner_from_document(room.document)
                save_acl(room.room_id, acl)
    # …and the group grants are expanded here: `role_of` takes the maximum of
    # the individual grant and whatever the person's groups hold.
    return access.role_of(acl, author, room.visibility, embargo=room.embargo,
                          groups_of=groups().expander())


def _role_now(room, member) -> Optional[Role]:
    """Il ruolo che questa persona ha in questa stanza **adesso**.

    ════════════════════════════════════════════════════════════════════════════
    ## PERCHÉ NON È `authorize()`

    Sono due domande diverse e mescolarle sarebbe caro. `authorize()` è la porta:
    fa anche il **bootstrap del proprietario**, che legge l'header dello studio
    (`owner_from_document` cammina il documento) e all'occorrenza **scrive**
    l'ACL. Sono cose che vanno fatte una volta, quando qualcuno entra.

    Rifarle a ogni operazione vorrebbe dire attraversare un documento da 1845
    nodi per ogni campo di una scheda, e — peggio — lasciare un percorso di
    scrittura sull'ACL dentro il cammino caldo. Questa funzione fa **solo** la
    risoluzione: leggi l'ACL, espandi i gruppi, torna il ruolo.

    ## E IL MODO SVILUPPO NON RILEGGE NIENTE

    Senza OIDC non ci sono identità: `authorize()` risponde `owner` per
    costruzione, e rileggere un ACL per risolvere un'identità che non esiste
    sarebbe teatro. La risposta è la stessa della porta, e costa zero.
    """
    if member.dev_mode:
        return Role.OWNER
    acl = load_acl(room.room_id)
    return access.role_of(acl, member.author, room.visibility,
                          embargo=room.embargo, groups_of=groups().expander())


async def _access_changed(websocket: WebSocket, room, member,
                          role: Optional[Role]) -> None:
    """Il ruolo di questa persona è cambiato mentre era dentro: dirglielo.

    **Un frame apposta, e non solo il rifiuto che segue.** Un rifiuto risponde a
    una cosa che hai provato a fare; questo dice che è cambiato il mondo. È la
    forma di `SessionRefused` in StratiField, dall'altro lato: là il difetto era
    che un rifiuto non si distingueva da una rete che manca, e qui sarebbe lo
    stesso difetto se l'unico segnale fosse un'operazione che non passa.

    Un client che riceve questo aggiorna la propria interfaccia **prima** di
    provare a scrivere — e chi è stato revocato smette di vedere un'interfaccia
    di scrittura che non funziona, che è il modo in cui un permesso tolto si
    legge come un'applicazione rotta.
    """
    was = getattr(member.role, "value", None)
    member.role = role
    await _send(websocket, envelope("access_changed", {
        "room": room.room_id,
        "author": member.author,
        "was": was,
        "role": getattr(role, "value", None),
        "can_write": bool(role and role.can_write),
        # LA PAROLA CHE DISTINGUE LE DUE COSE. «Revocato» e «declassato» si
        # gestiscono diversamente: il primo chiude la stanza, il secondo la
        # lascia aperta in lettura.
        "change": ("revoked" if role is None
                   else "granted" if was is None
                   else "changed"),
        # E COSA RESTA APERTO, detto invece che lasciato credere chiuso: chi è
        # dentro resta connesso e continua a leggere finché non se ne va.
        "still_connected": True,
    }, source="em-server"))
    # …e il roster lo dice a tutti: «chi c'è» e «chi può scrivere» sono una
    # domanda sola per chi guarda la lista.
    await _broadcast_presence(room)
    log.info("room %s: %s went from %s to %s mid-session",
             room.room_id, member.author, was, getattr(role, "value", None))


async def _deny(websocket: WebSocket, member, verb: str, reason: str) -> None:
    """Say no, out loud. A dropped message is indistinguishable from a network
    fault, and the person on the other end deserves the difference."""
    await _send(websocket, envelope("denied", {
        "verb": verb, "reason": reason,
        "role": getattr(member.role, "value", None),
        "can_write": bool(member.role and member.role.can_write),
    }, source="em-server"))


#: LA FRASE DI UN BIGLIETTO CHE NON VALE (1 gennaio 2027). Una sola per i tre
#: casi, già usato, scaduto, o di un'altra stanza, e comincia come quella di un
#: gettone rifiutato, perché il rimedio è lo stesso: chiederne uno nuovo.
#: Distinguerli a voce alta direbbe a chi tira a indovinare quali biglietti
#: sono esistiti; la stessa ragione del 410 unico di `handoff_tickets`.
TICKET_REFUSED = ("token refused: this ticket is expired, already used "
                  "or for another room")


def _spend_ws_ticket(ticket: str, room_id: str) -> Optional[Dict[str, Any]]:
    """Il biglietto del collegamento, speso alla porta: le pretese della persona
    che l'ha chiesto, o None se non vale.

    Le pretese sono quelle che il nodo ha verificato quando l'ha emesso,
    **`exp` del gettone originale compreso**: un biglietto non allunga la vita
    di un gettone. Se quel gettone è scaduto nei secondi fra l'emissione e
    l'apertura, il biglietto non vale, esattamente come non varrebbe il
    gettone presentato qui; e se scade dopo, `member.token_exp` porta lo
    stesso numero e la regola del 4401 (`_lapsed`) lo applica come sempre.
    """
    from . import handoff_tickets as biglietti

    try:
        spent = biglietti.WS_TICKETS.redeem(ticket, room_id)
    except biglietti.TicketRefused:
        return None
    claims = dict(spent.claims or {})
    exp = claims.get("exp")
    if isinstance(exp, (int, float)) and exp <= time.time():
        return None
    return claims


async def _authenticate(websocket: WebSocket, token: Optional[str],
                        ticket: Optional[str] = None,
                        room_id: str = "") -> Optional[Dict[str, Any]]:
    """Verify the handshake, or close the socket with a reason.

    Three ways in, in this order:

    · `?ticket=` (1 gennaio 2027), the one-use ticket from
      `POST /v1/rooms/{id}/ws-ticket`. The page asks for it with the token in
      `Authorization`, where a token belongs, and the address carries only a
      secret that is spent here, once, within thirty seconds, for this room.
      A ticket that is present and refused closes the door: it never falls
      back to a token sent alongside it.
    · `Authorization: Bearer`, which a native client can set.
    · `?token=`, which a browser without tickets still uses. It stays open
      while old pages are in the field, and when to close it is E.D.'s
      decision. What changed is the reason this comment used to give for it
      («a URL a TLS connection already protects»): the address is WRITTEN, in
      the node's own log (uvicorn's `WebSocket … [accepted]` line, measured on
      1 January 2027, now blanked by `problems.hide_url_secrets`), in a
      proxy's log and in the browser's console when the connection fails.
    """
    if ticket:
        claims = _spend_ws_ticket(ticket, room_id)
        if claims is None:
            await websocket.close(code=4401, reason=TICKET_REFUSED)
        return claims
    if not authenticator.settings.enforcing:
        # dev / no-auth: the same door the HTTP routes leave open on a laptop,
        # and `/v1/health` says so out loud rather than letting anyone assume.
        return {"sub": "anonymous", "em_dev_mode": True}
    header = websocket.headers.get("authorization") or ""
    scheme, _, from_header = header.partition(" ")
    raw = from_header.strip() if scheme.lower() == "bearer" else (token or "")
    if not raw:
        await websocket.close(code=4401, reason="missing bearer token")
        return None
    try:
        return authenticator.verify(raw)
    except Exception as exc:  # HTTPException from the verifier, or anything else
        detail = getattr(exc, "detail", None) or str(exc)
        await websocket.close(code=4401, reason=f"token refused: {detail}"[:120])
        return None


@ws_router.websocket("/rooms/{room_id}/ws")
async def room_socket(websocket: WebSocket, room_id: str,
                      token: Optional[str] = Query(default=None),
                      ticket: Optional[str] = Query(default=None),
                      since: Optional[str] = Query(default=None)) -> None:
    """Join a room, receive its snapshot, then live on the op stream."""
    await websocket.accept()
    claims = await _authenticate(websocket, token, ticket, room_id)
    if claims is None:
        return
    author = _identity(claims)

    # UN TOKEN DI SESSIONE VALE PER LA SUA STANZA E BASTA (11 dic 2026). Nasce
    # da un biglietto d'ingresso emesso dentro una stanza: portarlo altrove
    # sarebbe trasformare una scorciatoia in una chiave del nodo.
    suo = claims.get("em_room")
    if suo and suo != room_id:
        await websocket.close(code=4403, reason=(
            "this session token belongs to another room"))
        return

    # ── ENTRARE PER NOME È CREARE, E HA LA STESSA POLITICA (9 dic 2026) ────
    # Una stanza che non c'è nasce da chi entra per nome: è una decisione del
    # 3 ottobre («una stanza in cui sei entrato la trovi fra «Le tue»») e resta.
    # Quello che mancava è che questa porta non chiedeva la politica di
    # creazione del nodo, mentre `POST /v1/rooms` la chiede: nella prova PT30
    # del 9 dicembre la creazione di Prova Uno è stata rifiutata (profilo
    # `user`) e un attimo dopo Prova Due si è preso lo stesso id dal socket,
    # diventandone proprietario. Due porte sulla stessa stanza, una sola con
    # la serratura. Adesso la domanda è una: chi può creare una stanza su
    # questo nodo? `may_create` risponde (ed è `None` — sì — sul portatile
    # senza identità e con `EM_CREATE_POLICY=anyone`).
    if not ROOMS.exists(room_id):
        # importata qui come alla riga del nome delle persone: `people` tira
        # dentro il registro del nodo, e questo modulo lo si tiene leggero
        from . import people as people_module
        rifiuto = people_module.may_create(claims, "a room")
        if rifiuto:
            await websocket.close(code=4403, reason=(
                "no such room, and creating one needs the editor profile"))
            return

    try:
        room = await ROOMS.get(room_id)
    except RoomInTrash as exc:
        # nel cestino: la porta lo dice e si chiude (4410, come il 410 HTTP)
        await websocket.close(code=4410, reason=(
            f"room in the trash since {exc.trashed_at}")[:120])
        return
    except RoomUnreadable:
        # MICRO-DTC8, punto 3 · la stanza non si apre: un segnale suo, che non
        # è né la rete né i permessi — a chi ne ha diritto (le concessioni, non
        # il documento, che è proprio ciò che non si legge)
        await _say_unreadable(websocket, room_id, author, claims)
        return

    # ── the door ────────────────────────────────────────────────────────────
    # Authentication said WHO; this says WHETHER, and they are different
    # questions. A valid token used to be enough to enter any room and write to
    # it — the gap this closes.
    role = authorize(room, author, dev_mode=bool(claims.get("em_dev_mode")))
    if role is None:
        code = access.refusal_code(author)
        await websocket.close(
            code=code,
            reason=("not a member of this room" if code == 4403
                    else "this room needs a logged-in member"))
        return

    # DECISO PRIMA DI PARLARE, così `host_info` può dirlo e il replay può
    # obbedirci: una sola decisione, letta due volte.
    plan = _replay_plan(room, since)

    connection_id = uuid.uuid4().hex[:12]
    shown, whence = _name_for(author, claims)
    member = room.join(connection_id, websocket, author,
                       display=shown, display_from=whence,
                       badges=_badges_for(author),
                       role=role, dev_mode=bool(claims.get("em_dev_mode")))
    member.token_exp = claims.get("exp")
    member.auth = signature_auth(claims)
    # LA SESSIONE DI «APRI CON…» (1 gennaio 2027): se il token è nato da un
    # biglietto d'ingresso, questa porta la rinnova finché la persona c'è
    # (`_renew_session`). Letta dalle pretese, anche quando si entra col
    # biglietto del collegamento, che le porta intere.
    if claims.get("em_session"):
        member.session_id = str(claims.get("em_session"))
        member.session_until = claims.get("em_session_until")

    # ── the join: who you are, what the room is, what you missed ─────────────
    await _send(websocket, envelope("host_info", {
                            "tool": HOST_TOOL, "file": room_id,
                            "room": room_id, "connection_id": connection_id,
                            "author": author,
                            # WHAT YOU MAY DO, said at the door. A client that
                            # has to discover it by being refused shows an
                            # editing UI that does not work, which reads as a
                            # broken app rather than as a room you may only read.
                            "role": role.value,
                            "can_write": role.can_write,
                            # MICRO-DTC8, punto 3 · la stanza si apre, ma ha un
                            # guasto aperto (un documento che il cancello non
                            # legge, o diritti che non si leggono): detto alla
                            # porta, con chi può ripararla. None quando non c'è.
                            "room_fault": _fault_at_the_door(room_id, author, claims),
                            # LA FORMA DELLA STANZA (allineamento alla dev253):
                            # se la stanza ha convertito il documento, con quale
                            # libreria e quando, e il verdetto calcolato quando
                            # è entrato. Le voci intere sono nell'intestazione
                            # del documento, `header.room_form`. None se niente.
                            "room_form": _room_form_at_the_door(room),
                            # P4.3 · the compaction point this room has passed.
                            # A client whose own base is OLDER than this cannot
                            # safely replay its history — what it would re-assert
                            # has already been settled and forgotten here — so it
                            # is told the number and decides to re-sync instead.
                            # Announcing it is the difference between a gap that
                            # is handled and one that is discovered.
                            "gc_watermark": room.compacted_upto,
                            # COSA FARÀ IL SERVER CON QUESTA STANZA, detto alla
                            # porta. Un client che sa di essere coperto non ha
                            # bisogno di inventarsi un `request_save` a
                            # intervalli, e uno che vuole occuparsene da sé sa
                            # cosa deve dichiarare per farlo (`client_info`).
                            "keeping": _keeping_info(room),
                            # SE LA TUA STORIA VALE ANCORA QUI, e se no perché.
                            # Detto alla porta, e — questa è la differenza —
                            # **applicato** dal server: un client che ignora
                            # questa riga non riceve comunque il replay.
                            "replay": plan,
                            # §1 · OGNI QUANTO DICHIARARE DI ESSERCI, e dopo
                            # quanto silenzio questa stanza smette di dire che
                            # ci sei. Un client che li conosce può battere al
                            # ritmo giusto invece di inventarselo, e una soglia
                            # che nessuno può leggere è una politica segreta.
                            "presence": _beat_info(),
                            # LE POSIZIONI VIAGGIANO (23 ott 2026): questa
                            # stanza inoltra e tiene i frame `layout`. Detto,
                            # mai indovinato: un client senza questa parola
                            # tiene le posizioni sul suo schermo.
                            "layout": True,
                            # …e con le posizioni lo stato aperto/chiuso dei
                            # gruppi (`folded` nel frame `layout`)
                            "layout_folded": True,
                            # …e i gruppi di layout (`groups` nel frame
                            # `layout`, 29 dic 2026), gruppo per gruppo
                            "layout_groups": True,
                            # IL BIGLIETTO DEL COLLEGAMENTO (1 gen 2027): questa
                            # porta accetta `?ticket=` da `POST …/ws-ticket`,
                            # e `?token=` resta aperto accanto
                            "ws_ticket": True,
                            # «APRI CON…» DURA FINCHÉ SI LAVORA (1 gen 2027):
                            # per una sessione nata dal biglietto d'ingresso,
                            # che si rinnova, il passo e fin quando; None per
                            # un token del realm. Ogni passo arriva poi come
                            # frame `session_renewed`.
                            "session": _session_at_the_door(member),
                            # GLI UTENTI DI COLLAUDO (E.D., 1 gen 2027,
                            # `app/trial.py`): lo stesso blocco della carta del
                            # nodo — `{on, count}` e le frasi — perché l'editor
                            # lo dipinga rosso dentro la stanza. Il numero, mai
                            # i nomi
                            "trial": _trial_at_the_door(),
                            "layout_limits": _layout_limits(),
                            # CHI TIENE UN `.blend` (31 ott 2026): questa
                            # stanza conosce il verbo `hold`, e quanto dura
                            # una prenotazione senza segno
                            "holds": True,
                            "holds_ttl_seconds": holds_module.TTL_SECONDS,
                            "numbers": True,
                            "numbers_ttl_seconds": numbers_module.TTL_SECONDS,
                            "accepts_commands": False}, source="em-server"))
    await _send(websocket, envelope("snapshot", {
                            "doc": room.document,
                            "gc_watermark": room.compacted_upto,
                            "host": {"tool": HOST_TOOL, "file": room_id}},
                            source="em-server"))
    # presence closes the JOIN — three frames, always the same three, so a client
    # knows when it has arrived without counting
    await _broadcast_presence(room)
    # …E LE PRENOTAZIONI, SE CE NE SONO (31 ott 2026). Un quarto frame, ma solo
    # quando qualcuno tiene un `.blend`: la stretta di mano resta di tre frame
    # in una stanza senza prenotazioni, e chi entra in una che ne ha sa subito
    # cosa è in sola lettura invece di scoprirlo al primo `take` rifiutato.
    if room.holds.alive():
        await _send(websocket, _holds_frame(room))
    # …and only then the replay: what a late arrival missed comes as the stream
    # it would have received had it been here, not as part of the handshake
    # …E SOLO SE IL SERVER LO CONCEDE. Il piano è stato deciso alla porta e
    # annunciato in `host_info`; qui si obbedisce. Un client che ignora
    # l'annuncio non ottiene niente di diverso, che è il punto.
    for row in (room.replay_since(since) if plan["granted"] else []):
        # wrapped like any other op frame: what a client missed must arrive in
        # the SAME shape it would have had live, or a replay needs its own reader
        # — B2: the graph included, as the live fan-out names it
        op, graph_id = room.replay_entry(row)
        await _send(websocket, envelope("op", op, source="em-server",
                                        graph_id=graph_id))
    if since and not plan["granted"]:
        log.info("room %s refused a replay from %s: %s",
                 room_id, since, plan["reason"])
    member.watermark = room.last_op_at or now_iso()

    try:
        while True:
            raw = await websocket.receive_text()
            if room.retired is not None:
                # MICRO-RIP2 · LA STANZA È STATA RIPARATA sotto questa copia:
                # niente di quello che arriva si applica a una copia congedata
                # (non salverebbe, e chi scrive crederebbe di aver scritto).
                # Si dice e si chiude; riaprendo, lo snapshot è la riparazione.
                await say_repaired(websocket, room)
                break
            try:
                message = json.loads(raw)
            except (TypeError, ValueError):
                continue
            # Un frame è arrivato: il prossimo silenzio possibile di QUESTA
            # stanza è fra `QUIET_AFTER` secondi, e allora bisogna guardare
            # anche se per allora non parla più nessuno.
            WATCHER.heard(room)
            try:
                await _handle(room, member, websocket, message, author)
                # …e POI si guarda se il roster è cambiato. Dopo, non dentro:
                # `_handle` può aver già diffuso la presenza per conto suo (un
                # cambio di ruolo lo fa), e questa riga non deve rifarlo.
                await _refresh_presence(room)
            except TokenLapsed:
                # LA FIRMA NON VALE PIÙ: la frase è già partita (`denied`), ora
                # la porta. 4401 come al join: il client sa che il rimedio è un
                # token nuovo, non un nuovo tentativo con quello vecchio.
                await websocket.close(code=4401, reason="token expired")
                break
            except WireError as exc:
                # A speaker from another protocol version is TOLD, not
                # half-understood. There are no external clients to migrate, but
                # the day an old build connects it gets a sentence instead of an
                # edge with no ends.
                await _send(websocket, envelope(
                    "error", {"detail": str(exc), "wire": WIRE},
                    source="em-server"))
            except Exception as exc:      # noqa: BLE001
                # A relay that dies on one bad message takes the room's other
                # clients down with it. The connection survives and the sender is
                # told — a silent drop would look exactly like a network problem.
                await _send(websocket, envelope(
                    "error", {"detail": f"{type(exc).__name__}: {exc}"},
                    source="em-server"))
    except WebSocketDisconnect:
        pass
    finally:
        # …E SE SE N'È ANDATO GIÀ SILENZIOSO, non contava più come scrittore
        # presente da un pezzo: `writers_present()` l'aveva già tolto, quindi la
        # rete si era già riarmata e `emptied` sotto non ha più niente da fare.
        # Chiederlo con `writers_present` invece che con `member.role` tiene le
        # due domande allineate — «chi sa scrivere» e «da chi mi aspetto un
        # `request_save`» devono avere sempre la stessa risposta.
        could_write = (bool(member.role and member.role.can_write)
                       and not presence.is_quiet(member))
        room.leave(connection_id)
        # presence is ephemeral: leaving removes it, and nothing is written down
        # — `Room.departed` è in memoria e muore col processo, che è il senso in
        # cui il recinto 3 parlava (vedi `_remember_departure`).
        await _broadcast_presence(room)
        # …MA IL DOCUMENTO NON È EFFIMERO. Se se n'è andato l'ultimo che sapeva
        # scrivere, questo è l'istante in cui nessuno chiederà più niente — ed è
        # esattamente la forma in cui è sparita la scheda del 25 settembre: il
        # client che avrebbe dovuto chiedere `request_save` se n'era già andato.
        if could_write and not room.writers_present():
            await KEEPER.emptied(room)
        elif not room.members:
            KEEPER.forget(room_id)
            WATCHER.forget(room_id)


async def _handle(room, member, websocket: WebSocket, message: Dict[str, Any],
                  author: Optional[str]) -> None:
    kind, payload = read(message)          # …and a wrong version raises WireError

    # ── IL SEGNO DI VITA ─────────────────────────────────────────────────────
    # Qualunque frame, non solo il battito: chi lavora sta già dicendo di
    # esserci a ogni operazione, e chiedergli di dirlo due volte sarebbe
    # traffico per un fatto già noto. Una riga, in un posto solo, prima di
    # qualunque smistamento — così non esiste un verbo che si dimentichi.
    member.heard()
    # …e lo stesso segno di vita tiene viva la sessione di «Apri con…»
    # (1 gennaio 2027), PRIMA del controllo della scadenza qui sotto: un passo
    # chiesto quando la sessione vale ancora. Una già scaduta non si riapre.
    await _renew_session(room, member, websocket)

    if kind == "still_here":
        # §1 · IL NODO DICHIARA. Non è una risposta a una domanda del server, ed
        # è la differenza che conta: a una domanda automatica risponderebbe di
        # nuovo il livello che risponde ai PONG — cioè il browser, o il sistema
        # operativo, anche per una scheda congelata da dieci minuti. Questa la
        # manda il codice dell'applicazione, e se l'applicazione è ferma non
        # parte. È l'unica delle due che misura la cosa giusta.
        #
        # Non risponde niente: il segno di vita è già stato preso qui sopra, e
        # un `ack` a ogni battito raddoppierebbe il costo del meccanismo più
        # economico della stanza. Chi si accorge dei cambi di stato è il ciclo,
        # dopo ogni frame — non questo ramo, o solo un battito potrebbe
        # riportare qualcuno «dentro».
        return

    # ── the write gate ───────────────────────────────────────────────────────
    # A viewer reads. Everything that CHANGES something — an operation, or the
    # request that writes a snapshot — needs editor or better, and a refusal is
    # a frame with a reason rather than a silence: a client that saw its edits
    # vanish without a word would report a lost connection, and the room would
    # get blamed for a rule it applied correctly.
    if kind in _LAPSE_CHECKED and _lapsed(member):
        # §5 · IL TOKEN SI RILEGGE ANCHE LUI. La porta lo verificava al join e
        # basta: una sessione aperta alle 9 con un token da un'ora scriveva
        # ancora alle 17. Adesso la scrittura dopo la scadenza è rifiutata, con
        # la frase, e la sessione si chiude (`TokenLapsed` → 4401).
        await _deny(websocket, member, kind, TOKEN_LAPSED)
        raise TokenLapsed()

    if kind in _WRITING_VERBS:
        # §4 · IL RUOLO SI RILEGGE, e si rilegge QUI. Prima era congelato su
        # `member.role` alla porta, e la conseguenza è misurata: `US911: DOPO
        # la revoca`. Una sessione sopravviveva alla revoca del proprio accesso
        # perché `_authenticate` e `authorize` giravano una volta sola, prima
        # del ciclo, e nessuno li richiamava più.
        #
        # Costa una lettura dell'ACL per scrittura, ed è misurata invece che
        # sperata — vedi `tests/test_chi_ce_e_chi_non_ce_piu.py`.
        role = _role_now(room, member)
        if role != member.role:
            await _access_changed(websocket, room, member, role)
        if not (role and role.can_write):
            await _deny(websocket, member, kind,
                        "your access to this room has been withdrawn"
                        if role is None else
                        "this room is read-only for your role")
            return

    if kind == "op":
        # THE AUTHOR IS THE TOKEN'S, always. A client that names somebody else is
        # not lying to the relay, it is lying to everyone downstream — the stamp
        # is what the merge trusts (P4.1b), so it cannot be self-declared.
        #
        # The payload is otherwise **opaque**: copied, stamped, dated, forwarded.
        # That is the whole cure — there is no longer any envelope word to strip
        # out of it, so an edge's `source`/`target` cannot be mistaken for the
        # wire's "who sent this" (WIRE 2; the per-verb exception this replaces
        # was a symptom fix).
        op = dict(payload)
        # The client's own `author`, if it wrote one, is DROPPED before anything
        # else — not merely overwritten. In dev mode there is no token identity,
        # and "overwrite when we have one" quietly let a self-declared author
        # through exactly there. An author nobody verified is not an author.
        op.pop("author", None)
        if author:
            op["author"] = author
        # …and HOW THAT AUTHOR HAD ENTERED is the token's too (dev28, decision
        # 13): the access mode a client declares is written over by the one the
        # relay read at the door, in every place an op can carry one.
        op = _stamp_auth(room, op, member.auth, who=author)
        # …and so is the hand and the mode of a node's BIRTH, when the payload
        # brings one of its own (12 Oct 2026)
        op = _stamp_birth(room, op, member.auth, who=author)
        op.setdefault("ts", now_iso())
        graph_id = message.get("graph_id")
        async with room.lock:
            result = room.apply(op, graph_id)
            if not result.get("applied"):
                # stale / idempotent / refused: it is NOT news, and re-broadcasting
                # it would hand the other clients a regression to re-apply.
                # B1 · a graph the study does not have says so by name (`code`,
                # `graph_id`), so a client can put the sentence in its language
                refusal = {"applied": False, "reason": result.get("reason", ""),
                           "op": op}
                for key in ("code", "graph_id"):
                    if result.get(key):
                        refusal[key] = result[key]
                await _send(websocket, envelope("op_result", refusal,
                                                source="em-server"))
                return
            # B2 · the graph it WENT to, named in the log and in the fan-out —
            # also when the client did not name it (the active graph)
            graph_id = result.get("graph_id") or graph_id
            room.record(op, graph_id)
            outbound = envelope("op", op, source="em-server", graph_id=graph_id)
        await _fanout(room, outbound, skip=member.connection_id)
        await _send(websocket, envelope(
            "op_result",
            {"applied": True, "reason": result.get("reason", ""), "op": op,
             "graph_id": graph_id},
            source="em-server"))
        # LA RETE, DOPO AVER RISPOSTO. Ultima riga e fuori dal lock: chi ha
        # scritto ha già il suo `op_result` e gli altri hanno già l'operazione,
        # quindi un salvataggio che dura 26 ms sulla stanza più grande non è 26
        # ms di attesa per nessuno. E se scatta, `_keep` riprende il lock da
        # solo.
        await KEEPER.kept(room)
        return

    if kind == "layout":
        await _layout(room, member, websocket, message, payload, author)
        return

    if kind == "number":
        await _number(room, member, websocket, payload, author)
        return

    if kind == "hold":
        await _hold(room, member, websocket, payload, author)
        return

    if kind == "select":
        # awareness, soft and never a lock (design P4 §6)
        ids = payload.get("node_ids") or ([payload["node_id"]]
                                          if payload.get("node_id") else [])
        member.selection = [str(i) for i in ids]
        await _fanout(room, envelope("select", {
            "connection_id": member.connection_id,
            "author": author,
            "node_id": payload.get("node_id"),
            "node_ids": member.selection}, source="em-server"),
                      skip=member.connection_id)
        # NO presence broadcast here: the `select` frame IS the awareness
        # message, and sending the roster after every click would be noise the
        # clients have to filter. The selection travels with the next presence.
        return

    if kind == "request_snapshot":
        await _send(websocket, envelope("snapshot", {
            "doc": room.document,
            "gc_watermark": room.compacted_upto,
            "host": {"tool": HOST_TOOL, "file": room.room_id}},
            source="em-server"))
        return

    if kind == "request_save":
        # Il client chiede: per un relay, quello È lo snapshot. Passa da `_keep`
        # come tutto il resto, così `why` esiste sempre e un registro distingue
        # «l'ha chiesto qualcuno» da «è scattata la rete».
        #
        # E RESTA, adesso che c'è il differito, con il senso giusto: non è più
        # il rattoppo che sostituisce la rete, è l'INTENTO — una scheda è un
        # atto compiuto, e un atto compiuto si tiene subito invece che fra due
        # secondi.
        await _keep(room, keeping.BY_REQUEST, asked=True)
        return

    if kind == "client_info":
        # §2.3 · IL CLIENT DICHIARA, E CHI NON DICHIARA RICEVE LA RETE.
        #
        # Non c'è niente da rifiutare qui: l'assenza di questa frame è
        # l'impostazione sicura, quindi un client vecchio — che non sa nemmeno
        # che esista la domanda — non si rompe e non riceve un errore. Riceve
        # il differito, che è ciò che gli serviva senza saperlo.
        #
        # È una dichiarazione sulla DIVISIONE DEL LAVORO. Non dice chi è
        # seduto: quello si vede da una cosa sola, che la sessione è tenuta
        # aperta, e lo racconta la presenza.
        member.saves_itself = bool(payload.get("saves_itself"))
        await _send(websocket, envelope("host_info", {
            "tool": HOST_TOOL, "file": room.room_id, "room": room.room_id,
            "connection_id": member.connection_id,
            "layout": True,
            "layout_folded": True,
            "layout_groups": True,
            "holds": True,
            "holds_ttl_seconds": holds_module.TTL_SECONDS,
            "numbers": True,
            "numbers_ttl_seconds": numbers_module.TTL_SECONDS,
            "keeping": _keeping_info(room)}, source="em-server"))
        if not member.saves_itself:
            # Un client che si è appena tolto la responsabilità può avere
            # lasciato del lavoro non tenuto: la rete riparte da adesso.
            await KEEPER.kept(room)
        return

    if kind == "ack":
        # "I have applied everything up to here" — the watermark that makes
        # compaction safe. A client that never acks simply holds the GC back,
        # which is the failure direction we want.
        member.watermark = str(payload.get("ts") or member.watermark or now_iso())
        return


def _numbers_frame(room) -> Dict[str, Any]:
    return envelope("numbers",
                    {"numbers": numbers_module.RESERVATIONS.alive(
                        room.room_id, getattr(room, "document", None)),
                     "ttl_seconds": numbers_module.TTL_SECONDS},
                    source="em-server")


def _holds_frame(room) -> Dict[str, Any]:
    return envelope("holds", {"holds": room.holds.alive(),
                              "ttl_seconds": holds_module.TTL_SECONDS},
                    source="em-server")


async def _number(room, member, websocket: WebSocket, payload: Dict[str, Any],
                  author: Optional[str]) -> None:
    """`number` — chiedere il prossimo libero, tenerne uno, lasciarlo
    (`app/numbers.py`, 30 nov 2026).

    Lo stesso giro delle prese dei `.blend`: il ruolo si rilegge qui, un
    lettore vede l'elenco e riceve un `number_refused` con la frase invece di
    un silenzio, e una prenotazione nuova va a TUTTI nella stanza — chi l'ha
    chiesta compresa, perché quella è la sua conferma, e gli altri perché un
    numero tenuto da parte si vede come si vede un `.blend` aperto.
    """
    action = str(payload.get("action") or "")

    async def refuse(reason: str, extra: Optional[Dict[str, Any]] = None) -> None:
        body = {"action": action, "kind": payload.get("kind"),
                "area": payload.get("area", ""), "number": payload.get("number"),
                "reason": reason}
        body.update(extra or {})
        await _send(websocket, envelope("number_refused", body, source="em-server"))

    role = _role_now(room, member)
    if role != member.role:
        await _access_changed(websocket, room, member, role)
    if not (role and role.can_write):
        await refuse("this room is read-only for your role: you see the numbers "
                     "kept aside, and you do not keep one")
        return
    try:
        got = numbers_module.RESERVATIONS.ask(
            room.room_id, action, kind=payload.get("kind"),
            area=payload.get("area", ""), number=payload.get("number"),
            person=str(author or member.author or ""),
            display=str(getattr(member, "display", "") or author or ""),
            document=getattr(room, "document", None),
            force=bool(payload.get("force")),
            may_manage=bool(role and role.can_manage))
    except numbers_module.NumberError as exc:
        await refuse(str(exc))
        return
    if not got["ok"]:
        await refuse(got["reason"], {k: got[k] for k in ("holder", "unit") if got.get(k)})
        return
    if got.get("reservation"):
        # a chi ha chiesto, per primo, il numero che ha ottenuto: la lista
        # arriva subito dopo e dice la stessa cosa, ma non dice QUALE è suo
        await _send(websocket, envelope("number", {"reservation": got["reservation"]},
                                        source="em-server"))
    if got["changed"]:
        message = _numbers_frame(room)
        for socket in list(room.sockets.values()):
            await _send(socket, message)


async def _hold(room, member, websocket: WebSocket, payload: Dict[str, Any],
                author: Optional[str]) -> None:
    """`hold` — prendere, rinnovare, lasciare un `.blend` (`app/holds.py`).

    Il ruolo si rilegge qui come per le scritture: un lettore vede la lista ma
    non prende niente, e lo sa da un `hold_refused` con la frase (non da un
    silenzio). Una prenotazione cambiata va a TUTTI, chi l'ha chiesta compreso:
    è la sua conferma."""
    action = str(payload.get("action") or "")
    key = payload.get("key")

    async def refuse(reason: str, holder: Optional[Dict[str, Any]] = None) -> None:
        await _send(websocket, envelope("hold_refused", {
            "key": key, "action": action, "reason": reason, "holder": holder},
            source="em-server"))

    role = _role_now(room, member)
    if role != member.role:
        await _access_changed(websocket, room, member, role)
    if action in ("take", "renew") and not (role and role.can_write):
        await refuse("this room is read-only for your role: you may open the .blend "
                     "read only, not hold it")
        return
    try:
        got = room.holds.apply(
            action, key, person=str(author or member.author or ""),
            display=str(getattr(member, "display", "") or author or ""),
            host=str(payload.get("host") or ""), client=str(payload.get("client") or ""),
            connection_id=member.connection_id, force=bool(payload.get("force")),
            may_manage=bool(role and role.can_manage))
    except holds_module.HoldError as exc:
        await refuse(str(exc))
        return
    if not got["ok"]:
        await refuse(got["reason"], got.get("holder"))
        return
    if got["changed"]:
        message = _holds_frame(room)
        for socket in list(room.sockets.values()):
            await _send(socket, message)


def _layout_limits() -> Dict[str, Any]:
    """I limiti del frame `layout`, detti alla porta e in `/v1/health`."""
    return {"frame_max_bytes": LAYOUT_FRAME_MAX_BYTES,
            "frames_per_window": LAYOUT_FRAMES_PER_WINDOW,
            "window_seconds": LAYOUT_WINDOW_SECONDS}


async def _layout_refused(websocket: WebSocket, code: str, reason: str,
                          **extra: Any) -> None:
    await _send(websocket, envelope("layout_result", {
        "applied": False, "code": code, "reason": reason, **extra},
        source="em-server"))


async def _layout(room, member, websocket: WebSocket, message: Dict[str, Any],
                  payload: Dict[str, Any], author: Optional[str]) -> None:
    """Un frame `layout`: tenuto nel documento della stanza e mandato agli altri.

    Il cancello dei ruoli è già passato (`_WRITING_VERBS`). Qui i limiti: la
    misura del frame, la frequenza, la forma. **Nessuna risposta quando va
    tutto bene** — è un trascinamento, non una scheda, e un `ack` per ogni
    rilascio sarebbe traffico per niente; un `layout_result` quando c'è
    qualcosa da dire (un rifiuto, voci scartate).
    """
    size = len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
    if size > LAYOUT_FRAME_MAX_BYTES:
        await _layout_refused(websocket, "layout_too_large",
                              f"a layout frame of {size} bytes is over this "
                              f"room's {LAYOUT_FRAME_MAX_BYTES}",
                              bytes=size, limit=LAYOUT_FRAME_MAX_BYTES)
        return
    now = time.monotonic()
    member.layout_times = [t for t in member.layout_times
                           if now - t < LAYOUT_WINDOW_SECONDS]
    if len(member.layout_times) >= LAYOUT_FRAMES_PER_WINDOW:
        await _layout_refused(websocket, "layout_too_fast",
                              f"more than {LAYOUT_FRAMES_PER_WINDOW} layout "
                              f"frames in {LAYOUT_WINDOW_SECONDS:g} s: send one "
                              f"when a drag is released, not on every move",
                              limit=LAYOUT_FRAMES_PER_WINDOW,
                              window_seconds=LAYOUT_WINDOW_SECONDS)
        return
    member.layout_times.append(now)
    space = payload.get("space")
    positions = payload.get("positions")
    folded = payload.get("folded")
    groups = payload.get("groups")
    # a frame that only opens or closes groups, or only makes layout groups,
    # may come without positions
    if positions is None and (isinstance(folded, dict) or groups is not None):
        positions = {}
    if space is None and groups is not None:
        space = ""
    if not isinstance(space, str) or not isinstance(positions, dict) \
            or (folded is not None and not isinstance(folded, dict)):
        await _layout_refused(websocket, "layout_malformed",
                              "a layout frame is {space: string, positions: "
                              "{id: {x, y, w, h} | null}, folded?: {id: bool}, "
                              "groups?: [layout group]}")
        return
    whole = bool(payload.get("whole"))
    graph_id = message.get("graph_id")
    async with room.lock:
        result = room.apply_layout(graph_id, space, positions, whole=whole,
                                   swimlanes=payload.get("swimlanes"),
                                   canvas=payload.get("canvas"),
                                   folded=folded, groups=groups)
    if result.get("code"):
        await _layout_refused(websocket, result["code"], result.get("reason", ""),
                              **{k: result[k] for k in ("graph_id", "space", "group")
                                 if result.get(k)})
        return
    if result.get("applied"):
        body: Dict[str, Any] = {"space": space, "positions": result["positions"],
                                "connection_id": member.connection_id,
                                "author": author}
        if result.get("folded"):
            body["folded"] = result["folded"]
        if result.get("groups"):
            # i gruppi COME LI HA SCRITTI la stanza, interi, anche quelli che
            # il frame non nominava (un nodo ne è uscito); chi ha sciolto lo
            # dice `author`, come per le posizioni
            body["groups"] = result["groups"]
        if whole:
            body["whole"] = True
            for key in ("swimlanes", "canvas"):
                if payload.get(key) is not None and not space:
                    body[key] = payload[key]
        await _fanout(room, envelope("layout", body, source="em-server",
                                     graph_id=result.get("graph_id")),
                      skip=member.connection_id)
    if groups is not None:
        # I GRUPPI HANNO UNA RISPOSTA, al contrario di un trascinamento: sono
        # rari, e chi li manda deve sapere come la stanza li ha scritti — un
        # nodo che è uscito da un altro gruppo, un sotto-gruppo salito di un
        # piano perché il suo è stato sciolto
        await _send(websocket, envelope("layout_result", {
            "applied": bool(result.get("applied")), "space": space,
            "groups": result.get("groups") or [], "dropped": result.get("dropped") or [],
            "graph_id": result.get("graph_id")}, source="em-server"))
    elif result.get("dropped"):
        await _send(websocket, envelope("layout_result", {
            "applied": bool(result.get("applied")), "space": space,
            "dropped": result["dropped"], "graph_id": result.get("graph_id"),
            "reason": "not nodes of this graph"}, source="em-server"))
    await KEEPER.kept(room)


# ── THE OTHER TRANSPORT · apply, KEEP, and ANNOUNCE, in one place ────────────
#
# `room.apply` had two callers and only one of them carried the rest of the
# contract. The socket, above, applies under `room.lock`, records the operation
# and fans it out — and persistence is the client's to ask for (`request_save`),
# which is right for a socket: a relay that wrote the room on every keystroke
# would rewrite a study while somebody is typing in it.
#
# `POST /v1/photogrammetry` was the second caller, from a `threading.Thread`, and
# it had NONE of the rest. Measured on 9 September 2026 with a store behind the
# room: a job reporting `done` with `ops_applied: N`, a snapshot store holding
# NOTHING for that room, and zero operations announced. The model, its genesis
# event and its placement lived in a dictionary that dies with the process, and
# anybody in EMStudio had to reopen the room — with no way to know they should.
#
# WHY THE FIX CANNOT BE A `snapshot()` CALL IN THE THREAD: `room.lock` is an
# `asyncio.Lock`, and an async lock does not exclude a thread. Saving from there
# would buy persistence at the price of making the race likelier AND more
# destructive — `em.compact` walks the same nested structures `em.apply_op` is
# mutating. So the thread produces a DELTA and this coroutine does the rest, on
# the event loop, where it already happens for the socket.
#
# AND IT IS ONE FUNCTION rather than a recipe repeated at the second door,
# because that is the property that survives a third: a connector written next
# month gets the lock, the save and the announcement by calling this, and
# `test_write_paths.py` refuses a caller of `room.apply` from anywhere else.
def _stamp_auth(room, op: Dict[str, Any], auth: Optional[Dict[str, Any]], *,
                who: Optional[str]) -> Dict[str, Any]:
    """The op with the sender's access mode (``s3dgraphy.crdt.stamp_auth``);
    a correction is counted on the room and logged."""
    from s3dgraphy import api as em
    stamp = getattr(em, "stamp_auth", None)
    if stamp is None:
        # the pinned s3dgraphy predates dev28: the op goes on as it came, and
        # that is said — never a relay that drops every op until the pin moves
        log.warning("s3dgraphy %s has no stamp_auth (dev28): the access mode "
                    "of the op is the client's", getattr(em, "__version__", "?"))
        return op
    stamped, outcome = stamp(op, auth)
    if outcome == "corrected":
        room.auth_corrected += 1
        log.info("room %s: an op from %s declared another access mode; the "
                 "token's (%s) was written", room.room_id, who,
                 (auth or {}).get("mode"))
    return stamped


def _stamp_birth(room, op: Dict[str, Any], auth: Optional[Dict[str, Any]], *,
                 who: Optional[str]) -> Dict[str, Any]:
    """The op with the birth of its node signed by the sender: ``created_by``
    is the token's identity and ``created_auth`` the token's mode.

    MEASURED (12 Oct 2026): an ``add_node`` from the desktop with the token of
    `editor` carried ``data.created_by`` of the Dev User, and the CRDT keeps a
    payload's birth when it declares one (``_stamp_payload`` writes it only on
    a payload without ``created_at``). The node said the node had attested a
    hand that was not the token's — while ``modified_by`` and the field clocks
    were the token's. So a payload that brings its own birth gets the token's
    hand and mode written over it; one that brings none is left to the CRDT,
    which stamps it from the op. A different hand is counted on the room.

    Only the ops of a live client pass here: a seeded or imported em.json is a
    snapshot, and its stamps are kept as written.
    """
    if op.get("op") != "add_node":
        return op
    payload = op.get("node") if isinstance(op.get("node"), dict) else (
        op.get("data") if isinstance(op.get("data"), dict) else None)
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict) or not (
            "created_by" in data or "created_at" in data):
        return op
    declared = data.get("created_by")
    data = dict(data)
    # a mode with no hand beside it is nobody's mode
    for key, value in (("created_by", who), ("created_auth", auth if who else None)):
        if value:
            data[key] = dict(value) if isinstance(value, dict) else value
        else:
            data.pop(key, None)
    op = dict(op)
    op["node" if isinstance(op.get("node"), dict) else "data"] = {**payload,
                                                                  "data": data}
    if declared and declared != who:
        room.birth_corrected += 1
        log.info("room %s: an add_node from %s declared %s as the hand of its "
                 "birth; the token's was written", room.room_id, who, declared)
    return op


async def apply_from_connector(room, ops: List[Dict[str, Any]], *,
                               source: str,
                               graph_id: Optional[str] = None,
                               author: Optional[str] = None,
                               auth: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Apply a batch that came from something which is not a socket.

    Returns what landed, so the caller can put it on a job record. RAISES if the
    save fails — the caller is expected to report which half landed rather than a
    clean failure, and `photogrammetry.py` already does exactly that.

    THE ORDER IS THE CONTRACT: apply and keep under one lock (a snapshot taken
    between two operations of one delta would be a graph nobody wrote), announce
    afterwards, outside it — the same order the socket uses, for the same reason.
    """
    applied: List[Dict[str, Any]] = []
    refused: List[Dict[str, Any]] = []
    conflicts: List[Dict[str, Any]] = []
    async with room.lock:
        for op in ops:
            entry = dict(op)
            # THE AUTHOR IS THE CALLER'S, never the payload's — the same rule the
            # socket enforces by popping it: an author nobody verified is not an
            # author, and a connector's op is attributed to whoever asked for the
            # run.
            entry.pop("author", None)
            if author:
                entry["author"] = author
            # the caller's access mode, as the socket does (dev28)
            entry = _stamp_auth(room, entry, auth, who=author)
            entry = _stamp_birth(room, entry, auth, who=author)
            entry.setdefault("ts", now_iso())
            outcome = room.apply(entry, graph_id)
            # I CONFLITTI PER CAMPO, che s3Dgraphy calcola e che fino al 17
            # ottobre «non lasciavano mai il processo» (SYNC-FIELD-TO-CLOUD
            # §1.4): un campo dove un valore con un orologio ha perso — quello
            # di prima sovrascritto, o quello dell'operazione rifiutato — con
            # `loser_value`. Una prima scrittura su un campo vuoto non è un
            # conflitto e non compare.
            for esito in outcome.get("fields") or []:
                if isinstance(esito, dict) and (esito.get("loser") or {}).get("at"):
                    conflicts.append({"op": entry.get("op"), "id": entry.get("id"),
                                      "applied": bool(outcome.get("applied")),
                                      **esito})
            if outcome.get("applied"):
                went = outcome.get("graph_id") or graph_id
                room.record(entry, went)
                applied.append((entry, went))
            else:
                refusal = {"op": entry.get("op"), "id": entry.get("id"),
                           "reason": outcome.get("reason", "")}
                if outcome.get("code"):
                    refusal["code"] = outcome["code"]
                refused.append(refusal)
        # KEPT, and inside the lock: this is the one place in the process that
        # writes a room, and it stays the one place.
        info = room.snapshot(SNAPSHOT_STORE) if applied else None

    # ANNOUNCED, outside the lock and to everybody: there is no origin to skip —
    # a job is not a member of the room (the roster is for people), so nobody in
    # it has already seen these.
    for op, went in applied:
        await _fanout(room, envelope("op", op, source=source, graph_id=went))
    if info is not None:
        await _fanout(room, envelope("snapshot_written", info, source=source))
    return {"applied": len(applied), "refused": refused, "kept": info,
            "conflicts": conflicts}


async def keep_study_access(room, *, visibility: Optional[str] = None,
                            embargo: Optional[str] = None) -> None:
    """Write who sees the study into its header, and KEEP it — here, because
    this module is the one that saves a room (`test_write_paths`).

    `visibility` None leaves it; `embargo` None leaves it, "" clears it. Under
    the room's lock, like every other write of the document."""
    async with room.lock:
        header = room.document.setdefault("header", {})
        if visibility is not None:
            header["visibility"] = visibility
        if embargo is not None:
            header.pop("embargo_until", None)
            if embargo:
                header["embargo"] = embargo
            else:
                header.pop("embargo", None)
        # the room remembered its embargo (`Room.embargo`): read it again
        from .rooms import _UNREAD
        room._embargo = _UNREAD
        room.snapshot(SNAPSHOT_STORE, gc=False)


async def merge_from_peer(room, document: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Fold a room's graph delivered by a trusted node into this one, and KEEP it
    — here, because this module is the one that saves a room (`test_write_paths`).

    Returns the merge report, or **None when somebody is connected**: people in a
    room receive operations, not documents, and a document changed under their
    feet would be a copy diverging in silence. The driver tries again on its next
    round (`app/delivery.py`). Checked again under the lock, because a person may
    have entered between the caller's look and this one.

    NOT through `apply_from_connector`, on purpose: that path makes the CALLER the
    author of every operation, which is right for a job a person started and
    wrong here — the work arriving was done by the people whose stamps it
    carries, and re-stamping it with the node that delivered it is exactly the
    falsified provenance the delivery must not produce.
    """
    from . import delivery
    async with room.lock:
        if room.sockets:
            return None
        report = delivery.merge_document(room.document, document)
        if delivery.document_changed(report):
            room.touch()
            room.snapshot(SNAPSHOT_STORE, gc=False)
    return report


def replay_onto_scratch(room_id: str, document: Dict[str, Any], rows: list
                        ) -> tuple:
    """MICRO-RIP2 · the log of a room replayed onto a SCRATCH copy of an earlier
    revision, to propose a repair. Here because this module is the one that
    calls the arbiter (`test_write_paths`): the copy is a `Room` of its own,
    never registered, never kept, never announced — the person who confirms the
    repair is the one who makes it a revision. Raises if an operation does not
    apply at all. → (document, applied, refused, refusals)."""
    import copy as _copy
    from .rooms import Room
    room = Room(room_id, _copy.deepcopy(document), journal=None)
    applied = refused = 0
    refusals = []
    for row in rows:
        body, graph_id = room.replay_entry(row)
        outcome = room.apply(body, graph_id)
        if outcome.get("applied"):
            applied += 1
        else:
            refused += 1
            if len(refusals) < 10:
                refusals.append(
                    f"{body.get('op')} {body.get('id') or body.get('node_id') or ''}: "
                    f"{outcome.get('reason', '')}".strip())
    return room.document, applied, refused, refusals


#: MICRO-DTC8, point 3 · the close code of a room whose document does not
#: open: as the HTTP 503 the routes answer. Distinct from the network (1006,
#: 1011) and from permissions (4401, 4403): a client offers a repair to whoever
#: may make it (`may_repair` in the frame before it).
UNREADABLE_CLOSE = 4503

UNREADABLE_SENTENCE = (
    "This room does not open: its document will not read, and it needs a repair. "
    "Nothing has been lost from the node's records of it. — Questa stanza non si "
    "apre: il suo documento non si legge e va riparato.")


def may_repair(room_id: str, author: Optional[str], claims: Dict[str, Any]
               ) -> Tuple[bool, bool]:
    """(is a member or the operator, may repair) — from the grants and the
    node's operators, never from the document."""
    if claims.get("em_dev_mode"):
        return True, True
    from . import operators as ops
    try:
        if ops.is_operator(claims):
            return True, True
    except Exception:  # noqa: BLE001
        pass
    try:
        role = load_acl(room_id).role_for(author, groups_of=groups().expander()) \
            if author else None
    except Exception:  # noqa: BLE001 — the grants do not read: no promise
        return False, False
    return role is not None, bool(role is not None and role.can_manage)


def settle_form(room, store) -> Optional[Dict[str, Any]]:
    """LA STANZA CONVERTE IL DOCUMENTO QUANDO LO APRE (allineamento alla
    dev253, decisione di E.D. del 29 dic 2026, sera) — e nella stessa passata
    ne calcola il verdetto. Il perché e il come in `app/room_form.py`.

    Qui perché questo modulo è il solo che applica, registra e tiene una
    stanza (`test_write_paths`). Chiamata da `RoomRegistry.get` subito dopo
    aver costruito la copia di lavoro, senza `await` in mezzo: nessuno è
    ancora dentro, nessuno legge il documento prima che sia convertito, e
    non c'è niente da annunciare. Le operazioni vanno nel registro come
    quelle di chiunque: chi torna con una copia vecchia e un `since` riceve
    la conversione nel replay.

    Non impedisce MAI l'apertura: un errore si scrive nel log e sulla stanza
    (`room.form`), e la stanza si apre com'era."""
    from . import room_form
    try:
        if not room_form.needs_pass(room.document):
            return None
        at = now_iso()
        outcome = room_form.one_pass(room.document, at=at)
    except Exception as exc:  # noqa: BLE001 — never a condition of opening
        log.warning("room %s: the conversion at opening failed, the room opens "
                    "as it was: %s", room.room_id, exc)
        room.form = {"error": f"{type(exc).__name__}: {exc}"}
        return room.form
    applied = refused = 0
    for gid, ops in outcome["ops"].items():
        for op in ops:
            entry = dict(op)
            entry.setdefault("ts", at)
            result = room.apply(entry, gid)
            if result.get("applied"):
                room.record(entry, result.get("graph_id") or gid)
                applied += 1
            else:
                refused += 1
                log.info("room %s: an operation of the conversion was refused "
                         "(%s %s): %s", room.room_id, entry.get("op"),
                         entry.get("id") or entry.get("node_id"), result.get("reason"))
    if outcome.get("conversion"):
        outcome["conversion"]["applied"] = applied
        outcome["conversion"]["refused"] = refused
        if outcome.get("unsaid"):
            outcome["conversion"]["unsaid"] = outcome["unsaid"][:20]
    wrote = room_form.write_header(room.document, outcome)
    if wrote:
        room.touch()
    if applied:
        # UNA CONVERSIONE SI TIENE SUBITO: è la stanza che ha riscritto il
        # documento di qualcuno, e quello che ha scritto non deve vivere solo
        # in memoria. Il verdetto da solo invece NO: resta nell'intestazione e
        # va nello store col prossimo salvataggio della stanza. Scriverlo a
        # ogni prima apertura sarebbe un salvataggio (e una revisione) che
        # nessuno ha fatto, e un debito finto se lo si contasse in `unsaved`
        # (`/health` lo direbbe lavoro a rischio). Il prezzo: una stanza che
        # nessuno scrive ricalcola il verdetto alla prima apertura dopo un
        # riavvio, e una sola volta.
        room.unsaved += 1
        try:
            room.snapshot(store, gc=False)
        except Exception as exc:  # noqa: BLE001 — the keeping net takes it later
            log.warning("room %s: converted at opening, not kept yet: %s",
                        room.room_id, exc)
    room.form = {"ms": outcome.get("ms"), "applied": applied, "refused": refused,
                 "converted": bool(outcome.get("conversion")),
                 "verdict": bool(outcome.get("verdict"))}
    if outcome.get("conversion"):
        log.info("room %s converted at opening (s3dgraphy %s): %s operations, "
                 "%s refused, %.0f ms", room.room_id, room_form.library_version(),
                 applied, refused, outcome.get("ms") or 0)
    return room.form


def unreadable_frame(room_id: str, repairer: bool) -> Dict[str, Any]:
    return envelope("room_unreadable", {
        "room": room_id, "code": "room_unreadable", "detail": UNREADABLE_SENTENCE,
        "may_repair": repairer,
        "repair": f"/v1/rooms/{room_id}/repair" if repairer else None},
        source="em-server")


def _room_form_at_the_door(room) -> Optional[Dict[str, Any]]:
    try:
        from . import room_form
        return room_form.said(room.document)
    except Exception:  # noqa: BLE001 — a courtesy, never a condition of the join
        return None


def _fault_at_the_door(room_id: str, author: Optional[str],
                       claims: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    try:
        faults = getattr(ROOMS, "faults", None)
        if faults is None or not faults.is_open(room_id):
            return None
        origin = next((f["origin"] for f in faults.open_faults()
                       if f["room"] == room_id), None)
        if origin is None:
            return None
        repairer = may_repair(room_id, author, claims)[1]
        return {"origin": origin, "may_repair": repairer,
                "repair": f"/v1/rooms/{room_id}/repair" if repairer else None}
    except Exception:  # noqa: BLE001 — a courtesy, never a condition of the join
        return None


async def _say_unreadable(websocket: WebSocket, room_id: str,
                          author: Optional[str], claims: Dict[str, Any]) -> None:
    member, repairer = may_repair(room_id, author, claims)
    try:
        if not member:
            # a stranger hears what a stranger hears at any closed door
            code = access.refusal_code(author)
            await websocket.close(code=code, reason=(
                "not a member of this room" if code == 4403
                else "this room needs a logged-in member"))
            return
        await _send(websocket, unreadable_frame(room_id, repairer))
        await websocket.close(code=UNREADABLE_CLOSE,
                              reason="room does not open: it needs a repair")
    except Exception:  # noqa: BLE001 — a socket already gone
        pass


#: MICRO-RIP2 · the close code of a working copy retired by a repair: the room
#: is there, and better than before — open it again and its snapshot is the
#: repaired document. 4409 as the HTTP 409 a stale confirmation gets.
REPAIRED_CLOSE = 4409


def repaired_frame(room) -> Dict[str, Any]:
    """What a person in a room hears when a repair replaces its document."""
    info = dict(room.retired or {})
    return envelope("room_repaired", {
        "room": room.room_id, "at": info.get("at"),
        "revision": info.get("revision"), "method": info.get("method"),
        "detail": (("This room has been brought back to an earlier revision: "
                    "its document was replaced by a new revision. Open it again — "
                    "what you see now is no longer the room, and nothing you send "
                    "here is kept. — Questa stanza è stata riportata a una "
                    "revisione precedente: riaprila.")
                   if info.get("method") == "restore" else
                   ("This room has been repaired: its document was replaced by a "
                    "new revision. Open it again — what you see now is no longer "
                    "the room, and nothing you send here is kept. — Questa "
                    "stanza è stata riparata: riaprila."))}, source="em-server")


async def say_repaired(websocket: WebSocket, room) -> None:
    """The frame, then the door: 4409. Never raises — a socket already gone is
    a person already out."""
    try:
        await _send(websocket, repaired_frame(room))
        await websocket.close(code=REPAIRED_CLOSE,
                              reason="room repaired: open it again")
    except Exception:  # noqa: BLE001
        pass


async def _send(websocket: WebSocket, payload: Dict[str, Any]) -> bool:
    """Manda, e **dice se ci è riuscito**.

    Il valore di ritorno è nuovo, e non è un dettaglio di stile: `_fanout`
    muoveva il watermark di un membro dopo aver chiamato questa funzione, e
    questa funzione inghiottiva l'eccezione. Un socket rotto veniva quindi
    **accreditato di una consegna mai avvenuta**, e il watermark — che è
    l'argomento di sicurezza della compattazione — diventava una bugia
    esattamente su chi non stava ricevendo niente.

    Misurato il 30 settembre 2026 su un socket che esplode a ogni scrittura: un
    tentativo, zero byte consegnati, watermark avanzato lo stesso a
    `2026-09-30T12:00:00Z`. Inghiottire l'errore va bene — un relay che muore
    perché un client è caduto porta giù la stanza — ma **inghiottirlo e poi
    contarlo come riuscito è un'altra cosa**.
    """
    try:
        await websocket.send_text(json.dumps(payload, ensure_ascii=False))
        return True
    except Exception:      # a socket that died mid-write is a disconnect
        return False


async def _fanout(room, message: Dict[str, Any], *, skip: Optional[str] = None) -> None:
    """Send to everybody but the origin — the echo suppression the bridge already
    does, for the same reason: a client must not have to recognise its own work
    coming back."""
    body = message.get("payload") or {}
    for connection_id, socket in list(room.sockets.items()):
        if connection_id == skip:
            continue
        delivered = await _send(socket, message)
        member = room.members.get(connection_id)
        if member is not None and delivered and message.get("type") == "op":
            # the timestamp is a field OF THE OP, and the op lives in the payload
            #
            # …E SOLO SE È PARTITA DAVVERO (`delivered`). Il watermark misura la
            # CONSEGNA, e prima di questa riga misurava il TENTATIVO — vedi
            # `_send`, e `Room.gc_watermark` per cosa ne dipende.
            member.watermark = str(body.get("ts") or member.watermark or "")


def _roster_shape(room) -> tuple:
    """L'impronta di ciò che il roster DICE, per sapere se è cambiato.

    Solo le cose che una persona vede cambiare: chi c'è, che stato ha, che ruolo
    ha. **Non** `silent_for_seconds`, che si muove di un secondo al secondo e
    renderebbe «è cambiato» sempre vero — e la presenza tornerebbe a essere il
    traffico che il battito è stato progettato per non produrre.
    """
    return tuple(sorted(
        (m.connection_id, presence.state_of(m),
         getattr(m.role, "value", m.role))
        for m in room.members.values()))


def _name_for(author, claims) -> tuple:
    """Il nome da mostrare accanto a chi è nella stanza, e DA DOVE viene.

    Tre fonti, in quest'ordine, e l'ordine è un giudizio: **chi ha firmato
    l'accesso viene prima del registro del nodo**. Il token lo scrive l'identità
    con cui quella persona è entrata adesso; il registro è ciò che il nodo
    sapeva di lei, e può essere vecchio di mesi.

    1. `token` — il claim `name`. C'è quando l'identità lo porta.
    2. `register` — il nome che il nodo conosce (`people.json` e la lista degli
       accreditati, gli stessi di `GET /v1/people`). Serve al caso che sul
       nodo del CNR è la regola e non l'eccezione: un accesso mediato da ORCID
       che non porta nessun `name`, e un roster che finiva per mostrare
       «0000-0002-…» a chi cercava una persona.
    3. `id` — non c'è nessun nome, e quello che si legge è l'identificatore.
       Si dice invece di travestirlo: un iD mostrato come nome è un nome finto.

    Il registro si legge una volta sola, all'ingresso: un nome cambiato mentre
    la persona è seduta è un caso che non vale una lettura per frame.
    """
    said = str((claims or {}).get("name") or "").strip()
    if said:
        return said, "token"
    if author:
        try:
            from . import people as people_module
            person = people_module.registry().get(author)
            if person is not None and (person.name or "").strip():
                return person.name.strip(), "register"
        except Exception:                  # noqa: BLE001
            #: il registro è una comodità: se non si legge, si mostra l'iD e si
            #: dice che è un iD, invece di far cadere un ingresso nella stanza.
            pass
    return str(author or "anon"), "id"


def _badges_for(author) -> list:
    """Quello che il nodo sa di questa persona e che a chi guarda serve.

    Oggi uno solo, e vale la pena dire perché è utile prima di dire com'è
    fatto: su uno scavo, sapere **chi continua a lavorare quando cade la rete**
    cambia come ci si organizza. Una persona con una password locale sul nodo
    da campo resta dentro; chi entra solo attraverso l'identità federata, no.

    **Solo sul nodo da campo** (E.D., 1 dic 2026). Là è informazione di
    servizio per una squadra che si conosce; su un nodo istituzionale con
    cinquanta persone sarebbe un indizio su quali account esistono, e non è
    una cosa che il roster di una stanza deve dire.

    **Tre stati, e il terzo è il motivo di questa forma.** `yes` e `no` sono
    risposte; «non l'ho potuto leggere» **non è un badge**, è un badge che non
    c'è. Un pallino grigio che significa «credo di no» sul campo è peggio di
    nessun pallino, perché è lì che la gente ci fa affidamento.

    Si chiama una volta, all'ingresso: `facts()` interroga Keycloak, e farlo a
    ogni ridiffusione del roster vorrebbe dire martellarlo ogni volta che
    qualcuno si muove.
    """
    if not author:
        return []
    try:
        from . import keycloak_admin, node_kind
        if node_kind.kind() != "field":
            return []
        kc = keycloak_admin.admin()
        if not kc.configured():
            return []
        has = kc.facts(author).get("password")
    except Exception:                      # noqa: BLE001
        #: un badge è una comodità: se non si legge, si tace e si entra lo
        #: stesso. Nessun badge non è mai «no».
        return []
    if has is None:
        return []
    return [{"badge": "offline_password", "state": "yes" if has else "no",
             "from": "keycloak"}]


async def _broadcast_presence(room) -> None:
    room.roster_shape = _roster_shape(room)
    message = envelope("presence", {"room": room.room_id,
                                    "members": room.presence(),
                                    # IL TERZO STATO. Non dentro `members`: chi
                                    # è uscito non è un membro, e infilarcelo
                                    # obbligherebbe ogni client a filtrare una
                                    # lista che credeva di poter disegnare.
                                    "left": room.departures(),
                                    "beat": _beat_info()},
                       source="em-server")
    for socket in list(room.sockets.values()):
        await _send(socket, message)


def _beat_info() -> Dict[str, Any]:
    """I numeri del battito, detti a chi entra. Una soglia che nessuno può
    leggere è una politica segreta — la stessa ragione per cui `_keeping_info`
    manda le sue."""
    return {"every_seconds": presence.BEAT_SECONDS,
            "quiet_after_seconds": presence.QUIET_AFTER,
            "verb": "still_here"}


async def _refresh_presence(room) -> None:
    """Ri-derivare gli stati e diffondere **solo se qualcosa è cambiato**.

    Si chiama a ogni frame in arrivo, da chiunque: un frame è un segno di vita
    per chi lo manda, e insieme l'occasione di accorgersi che un ALTRO ha
    smesso di darne. Costa un confronto di tuple; il fan-out costa un roster per
    presente, e per questo parte solo quando c'è qualcosa di nuovo da dire.
    """
    if _roster_shape(room) == getattr(room, "roster_shape", None):
        return
    await _broadcast_presence(room)
    # …E IL SALVATAGGIO, perché uno stato che cambia può aver tolto alla stanza
    # il suo ultimo scrittore **senza che nessuno abbia chiuso niente**.
    #
    # `emptied` e non `kept`, e la differenza è tutta qui: `kept` arma la rete e
    # aspetta la quiete, il che va benissimo finché c'è qualcuno che potrebbe
    # chiedere. Quando non c'è più nessuno da cui aspettarsi un `request_save`,
    # aspettare è esattamente ciò che è costato la scheda del 25 settembre — e
    # `emptied` è la funzione scritta per quell'istante lì. Che stavolta nessuno
    # abbia chiuso un socket non cambia la situazione della stanza di una virgola.
    #
    # `emptied` non fa niente se non c'è niente da salvare, quindi un roster che
    # cambia per un motivo qualunque non produce scritture a vuoto.
    if not room.writers_present():
        await KEEPER.emptied(room)
    else:
        await KEEPER.kept(room)


async def _sweep_presence(room) -> None:
    """Il colpo di scopa del temporizzatore: identico al risveglio di un frame,
    e per questo è la stessa funzione. Serve al caso in cui **non arriva nessun
    frame** perché l'unico rimasto si è congelato — vedi `presence.Watcher`."""
    await _refresh_presence(room)


#: Uno per processo, come le stanze e come la rete dei salvataggi.
WATCHER = presence.Watcher(_sweep_presence)
