"""The room: a study, its working copy, its op-log, and who is in it.

P4.2 is where StratiGraph Server stops being stateless, and the honest thing to do is to
say exactly where the state is and why it is allowed. Three fences, and they are
the contract:

1. **The durable truth is outside the process** — `store.py`. What lives here is
   a *working copy*, rebuilt from the snapshot when a cold room is opened. The
   process can die; the study does not.
2. **Convergence lives in s3Dgraphy.** This module calls `s3dgraphy.api` and
   contains no merge, no clock comparison, no tombstone rule. The relay applies
   and re-broadcasts; the CRDT converges regardless of order, which is exactly
   why a relay is enough and a transformer (OT) is not needed.
3. **Presence is ephemeral.** Who is connected lives in RAM, is lost on restart,
   and that is correct: presence is about *now*. Nothing in it is durable, so
   nothing in it needs a store.

4. **The room's own record is DURABLE and THIN** (`RoomDescriptor`, below): a
   room exists before anybody connects, it can be listed, and it *references*
   1..N containers instead of being one. Everything heavy stays in the
   containers, the object store and the DTC corpus — and membership stays in
   `access.py`, projected on read rather than copied in.

Scaling seam, declared and NOT implemented: one instance owns a room (sticky
routing by `room_id`). Several replicas would need the op-log outside the process
— a Redis stream or the object store — and every `broadcast` here would become a
publish. The shape is ready for that; tonight it would be an untested moving part
in a component that just gained state.
"""

from __future__ import annotations

import asyncio
import inspect
import time
import uuid
from dataclasses import dataclass, field
import logging
from typing import Any, Dict, List, Optional, Set

from s3dgraphy import api as em

from . import holds
from . import presence
from .oplog import journal_for
from .store import RoomStore, SnapshotStore, deep_copy, room_store_from_env

#: s3Dgraphy from dev39 takes the STUDY beside the section, and refuses an edge
#: towards a node of another graph (`crdt.edge_outside_graph`, B3). Asked once,
#: so a node still on an older pin keeps working — without that refusal.
_APPLY_TAKES_STUDY = "study" in inspect.signature(em.apply_op).parameters

#: B1 · the sentence of a refusal for a graph the study does not have. A
#: refusal, not a fallback: until 5 Oct 2026 an unknown `graph_id` fell
#: silently on the active graph, and a routing mistake became a write into the
#: wrong graph.
UNKNOWN_GRAPH = "unknown_graph"
#: the group a VIEW makes for a unit's loose paradata (EMStudio's implicit
#: paradata group): `implicit-pd:<unit id>`. Not a node of the document; a
#: room keeps which of them are OPEN (`layout.open_implicit`), the rest closed
IMPLICIT_VIEW_GROUP = "implicit-pd:"


def unknown_graph_sentence(graph_id: str) -> str:
    return f"the graph '{graph_id}' is not in this study"

#: How many recent operations a room keeps so a late arrival can catch up
#: without a fresh snapshot. Bounded on purpose: an unbounded log is a memory
#: leak with a good excuse.
log = logging.getLogger("stratigraph.rooms")

OPLOG_LIMIT = 512

#: "not looked up yet", distinct from "looked up and there is none".
_UNREAD = object()


def now_iso() -> str:
    """The clock this server stamps with — UTC, seconds, the EM spelling."""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


@dataclass
class Member:
    """One connected client. Ephemeral by construction — see fence 3."""

    connection_id: str
    #: the ORCID (or subject) from the TOKEN, never what the client said it was
    author: Optional[str]
    display: str = ""
    #: DA DOVE VIENE QUEL NOME (1 dic 2026). Tre risposte e nessuna è un
    #: dettaglio: `token` l'ha detto chi ha firmato l'accesso, `register` lo sa
    #: il nodo dalla sua lista degli accreditati, `id` vuol dire che un nome
    #: non c'è e quello che si legge è l'identificatore. Un roster che le
    #: appiattisse farebbe passare «0000-0002-…» per un nome e, peggio,
    #: farebbe sembrare dichiarato un nome che il nodo ha solo dedotto.
    display_from: str = "id"
    #: I BADGE: cose vere che il nodo sa di questa persona e che a chi guarda
    #: il roster servono (1 dic 2026). Una lista e non un campo per volta,
    #: perché il prossimo — la foto — non deve far cambiare di nuovo il
    #: contratto del socket a tutti i tool. Ogni badge porta il suo stato e da
    #: dove viene; un badge ASSENTE vuol dire «il nodo non lo sa», che non è
    #: «no». Si risolvono una volta all'ingresso: una domanda per persona per
    #: connessione, mai una per ogni ridiffusione del roster.
    badges: List[Dict[str, Any]] = field(default_factory=list)
    #: dev28 · HOW this member had entered, from the TOKEN
    #: (`identity.signature_auth`): the access mode the relay stamps on every op
    #: it forwards (`s3dgraphy.crdt.stamp_auth`), never the client's declaration
    auth: Optional[Dict[str, Any]] = None
    #: what this member may do here (`access.Role`). Resolved at the door and
    #: carried, so the write gate is a comparison and not a second lookup —
    #: re-resolving per message would let a revocation take effect mid-session
    #: for some verbs and not others, which is worse than a rule that holds for
    #: the length of a connection and is re-read when they come back.
    role: Optional[Any] = None
    #: what this member has selected — the awareness channel, soft, no locks
    selection: List[str] = field(default_factory=list)
    #: the instant of the last operation this member has been sent. The minimum
    #: across members is what makes compaction safe (see `gc_watermark`).
    watermark: Optional[str] = None
    joined_at: str = field(default_factory=now_iso)
    #: §2.3 · IL CLIENT DICHIARA se dei salvataggi si occupa lui.
    #:
    #: `False` è l'assenza di dichiarazione, ed è l'impostazione SICURA: un
    #: client vecchio — che non sa nemmeno che esista la domanda — riceve la
    #: rete d'ufficio invece di un errore. EMStudio chiede `request_save` e
    #: oggi non dichiara niente: prende la rete in più, che è la direzione
    #: giusta in cui sbagliare.
    #:
    #: **È UNA DICHIARAZIONE SULLA DIVISIONE DEL LAVORO, NON UNA POSTURA.**
    #: Dice chi scrive il file, non chi è seduto in questa stanza. Sedersi si
    #: vede da una cosa sola — che la sessione è tenuta aperta — e la presenza
    #: la racconta `as_presence`, non questo campo.
    saves_itself: bool = False
    #: SE QUESTA CONNESSIONE È IN MODO SVILUPPO. Serve a rivalutare il ruolo a
    #: ogni scrittura senza rifare il giro dell'autenticazione: in dev non ci
    #: sono identità, quindi non c'è niente da rivalutare e la risposta è
    #: `owner` come alla porta.
    dev_mode: bool = False
    #: QUANDO SCADE IL TOKEN con cui questa connessione è entrata (`exp`, epoca
    #: in secondi), o None in modo sviluppo. La porta lo verificava una volta
    #: sola, al join: una sessione aperta sopravviveva al proprio token — la
    #: firma valeva finché il socket restava su, cioè anche ore dopo che il
    #: realm aveva smesso di garantirla. Tenuto qui perché il cancello delle
    #: scritture (`ws._handle`) lo guardi a ogni verbo che cambia qualcosa.
    token_exp: Optional[float] = None
    #: LA SESSIONE DI «APRI CON…» che questa connessione porta, se la porta
    #: (1 gennaio 2027): il suo nome interno (`em_session`) e il tetto oltre il
    #: quale non si rinnova. None per un token del realm, che si rinnova col
    #: realm. Li legge `ws._renew_session`.
    session_id: Optional[str] = None
    session_until: Optional[float] = None
    #: L'ULTIMO ISTANTE IN CUI SI È SENTITO QUESTO CLIENT, in due orologi.
    #:
    #: `last_seen` è ISO perché viaggia e lo legge una persona; `last_seen_mono`
    #: è monotòno perché le DURATE si misurano con un orologio che non torna
    #: indietro. Con l'ora del muro, una correzione NTP produce «silenzioso da
    #: -4 minuti», che è un difetto che si vede solo in produzione.
    #:
    #: **Qualunque frame in arrivo li muove**, non solo il battito: chi lavora
    #: sta già dicendo di esserci a ogni operazione, e farglielo dire due volte
    #: sarebbe traffico per un fatto già noto.
    last_seen: str = field(default_factory=now_iso)
    last_seen_mono: float = field(default_factory=presence.monotonic)
    #: gli istanti (monotòni) degli ultimi frame `layout` di questa
    #: connessione: il limite di frequenza (`ws.LAYOUT_FRAMES_PER_WINDOW`)
    layout_times: List[float] = field(default_factory=list)

    def heard(self) -> None:
        """Un segno di vita. Una riga sola, chiamata da un posto solo."""
        self.last_seen = now_iso()
        self.last_seen_mono = presence.monotonic()

    def as_presence(self) -> Dict[str, Any]:
        # The role travels with presence too: "who is here" and "who may write"
        # is one question for the person reading the roster, and a client that
        # had to ask separately would draw a room where everybody looks alike.
        #
        # E DA STANOTTE ANCHE LO STATO. `state` è `in` o `quiet`, DERIVATO qui e
        # non memorizzato da nessuna parte: uno stato scritto avrebbe bisogno di
        # qualcuno che lo aggiorni, e quel qualcuno può restare indietro. Così è
        # vero nell'istante in cui lo si chiede.
        state = presence.state_of(self)
        silent = presence.silent_for(self)
        entry = {"id": self.connection_id, "author": self.author,
                 "display": self.display, "display_from": self.display_from,
                 "badges": list(self.badges),
                 "selection": list(self.selection),
                 "role": getattr(self.role, "value", self.role),
                 # …E LA RISPOSTA, non solo il nome del ruolo. Il commento qui
                 # sopra dichiarava che «chi c'è e chi può scrivere sono una
                 # domanda sola», e il roster rispondeva a metà: misurato il
                 # 3 ottobre, la riga di una revocata diceva `role: null` e
                 # niente altro, che è indistinguibile da «il ruolo non lo so».
                 #
                 # Il resto lo faceva chi legge, tenendosi in casa la tabella
                 # dei ruoli — cioè una copia di `Role.can_write` che si allinea
                 # oggi e diverge il giorno che ne arriva un quinto. Il server
                 # la sa: la dice.
                 "can_write": bool(self.role is not None
                                   and getattr(self.role, "can_write", False)),
                 "joined_at": self.joined_at,
                 "state": state,
                 "last_seen": self.last_seen}
        if state == presence.QUIET:
            # DA QUANDO, non «da quando me ne sono accorto». Chi scava accanto a
            # Elisa decide se aspettarla, e la differenza fra «tace da tre
            # minuti» e «tace da dieci secondi» è tutta la decisione.
            entry["quiet_since"] = self.last_seen
            entry["silent_for_seconds"] = int(silent)
            entry["silent_for"] = presence.hhmm(silent)
        return entry


def _provenance_is_not_an_origin(op: Dict[str, Any], room_id: str = "") -> Dict[str, Any]:
    """Una riga scritta prima del 15 dicembre 2026, letta per quello che dice.

    Fino a quel giorno la provenienza di una registrazione veniva timbrata
    sulla chiave `source` di ogni operazione, e `source` su un arco è **da dove
    parte**: quegli archi, nel registro, portano un oggetto al posto di un id.

    Qui si riconosce il caso — un `source` che è un dizionario non è mai
    l'origine di un arco — e lo si legge come provenienza, lasciando l'arco
    senza origine: è la verità di quella riga, e un'origine inventata sarebbe
    peggio del buco. Lo si dice anche nel log, così chi guarda un registro
    vecchio sa perché quell'arco non si ricollega.

    Il registro sul disco resta com'era: si corregge alla lettura, mai
    riscrivendo — la stessa regola delle righe che non dicevano il loro grafo
    (`Room.replay_entry`, B2).
    """
    sorgente = op.get("source")
    if not isinstance(sorgente, dict):
        return op
    letta = dict(op)
    letta.pop("source", None)
    letta.setdefault("provenance", dict(sorgente))
    if str(op.get("op") or "") in ("add_edge", "remove_edge"):
        log.warning("the room %s has an old operation whose edge lost its "
                    "origin to a provenance stamp: %s", room_id or "?",
                    op.get("id") or op.get("edge_type") or "an edge")
    return letta


class Room:
    """One study, live.

    The working copy is a container document (`{"graphs": {...}}`) — the same
    shape the file on disk has, because the relay must never invent a second
    representation of a project.
    """

    def __init__(self, room_id: str, document: Dict[str, Any],
                 journal: Optional[Any] = None):
        self.room_id = room_id
        self.document = document
        #: LA FINESTRA IN MEMORIA, veloce, 512 operazioni. Serve il caso normale
        #: — un client che si riaffaccia dopo qualche minuto — e muore col
        #: processo, come è sempre stato.
        self.oplog: List[Dict[str, Any]] = []
        #: LA MEMORIA PROFONDA (`app/oplog.py`), che invece dura. Si legge solo
        #: quando la finestra non arriva abbastanza indietro, cioè quasi mai.
        #: `None` quando lo store è in memoria: là non c'è niente che
        #: sopravviva al processo, e un registro che finge di durare sarebbe
        #: peggio di nessun registro.
        self.journal = journal
        self.members: Dict[str, Member] = {}
        self.sockets: Dict[str, Any] = {}
        #: CHI È USCITO, di recente. In memoria, limitata (`DEPARTED_KEPT`), e
        #: mai scritta in nessuno store — vedi `_remember_departure` per perché
        #: questo non viola il recinto 3.
        self.departed: Dict[str, Dict[str, Any]] = {}
        #: L'IMPRONTA DELL'ULTIMO ROSTER DIFFUSO. Serve a `ws.py` per diffondere
        #: la presenza **solo quando cambia**: senza, un battito ogni dieci
        #: secondi per dieci presenti costerebbe cento volte se stesso in roster
        #: rimandati per non dire niente di nuovo.
        self.roster_shape: Optional[tuple] = None
        #: CHI TIENE QUALE `.blend` (31 ott 2026, `app/holds.py`). In memoria
        #: come la presenza: un riavvio le libera, i client le riprendono al
        #: loro prossimo rinnovo.
        self.holds = holds.Holds()
        self.lock = asyncio.Lock()
        #: dev28 · how many ops arrived declaring an access mode other than the
        #: one the sender's token says, and were corrected by the relay. In
        #: memory: a count to read and to say aloud, not a record
        self.auth_corrected: int = 0
        #: …and how many `add_node` arrived declaring a birth (`created_by`) by
        #: another hand than the token's, written over by the relay
        self.birth_corrected: int = 0
        self.snapshot_at: Optional[str] = None
        self.last_op_at: Optional[str] = None
        #: QUANTE OPERAZIONI SONO STATE APPLICATE DOPO L'ULTIMO SALVATAGGIO.
        #:
        #: Non «quando ho salvato»: quella è una data, questa è un rischio. Una
        #: stanza che ha applicato centoquaranta operazioni e non è mai stata
        #: salvata aveva esattamente lo stesso aspetto di una salvata a ogni
        #: giro, e il 25 settembre una scheda di 26 campi è sparita così.
        self.unsaved: int = 0
        #: P4.3 · how far this room has been COMPACTED. Announced to every client
        #: (`host_info`, `snapshot`) because it is the one number a client needs
        #: to know whether its own history is still reconcilable here: below this
        #: point the room no longer holds what a replay would argue with.
        #: RIPRESO DAL REGISTRO, se ce n'è uno. Vive in memoria come prima, ma
        #: adesso riparte da dove era: dopo un riavvio il documento sul disco è
        #: già compattato, e un `None` qui lascerebbe rigiocare operazioni che
        #: la compattazione ha reso pericolose. Vedi `Journal.mark_compacted`.
        self.compacted_upto: Optional[str] = (journal.compacted_upto()
                                              if journal is not None else None)
        #: lazily read, see the `embargo` property. `_UNREAD` and not None
        #: because "no embargo" is an answer worth remembering too.
        self._embargo: Any = _UNREAD
        #: MICRO-DTC8 · what the library raised when this room read its
        #: study's embargo — None when it read (or was never asked)
        self.embargo_error: Optional[BaseException] = None
        #: Bumped on every write to this room's document. The digest index
        #: (`app/digest_index.py`) watches it, and that is the whole design: an
        #: index that expired on a TIMER would be a *cache of an embargo*, and an
        #: embargo read from a cache is precisely what the asset gate promises
        #: not to do. A revision is not a clock — it changes when the document
        #: changes, which is the only moment the answer can.
        self.revision: int = 0
        #: …and WHICH working copy this is. A room dropped and rebuilt (a
        #: `forget`, a fresh registry, a snapshot restored) is a different
        #: document with the same name and a revision that starts again at zero:
        #: without this, a derived index keyed on (room_id, revision) would hand
        #: the new room the old room's answers. Measured — two tests, same room
        #: id, different embargo, and the second read the first's.
        self.instance: str = uuid.uuid4().hex[:12]
        #: CONGEDATA (MICRO-RIP2, «la stanza viva»): quando una riparazione
        #: scrive una revisione nuova sotto una copia di lavoro aperta, questa
        #: copia smette di essere la stanza. Non salva più (`snapshot` la
        #: rifiuta), e chi ci sta dentro viene mandato a riaprirla
        #: (`ws.py`, 4409). Altrimenti il prossimo salvataggio — differito, a
        #: un'uscita, a un `request_save` — scriverebbe la copia vecchia sopra
        #: la riparazione. `None` finché è la stanza; dopo, chi, quando, quale
        #: revisione l'ha sostituita.
        self.retired: Optional[Dict[str, Any]] = None
        #: LA PASSATA DELL'APERTURA (allineamento alla dev253, `ws.settle_form`):
        #: quanto è durata, quante operazioni, se ha convertito — o l'errore.
        #: None quando non è servita. Quello che resta è in `header.room_form`.
        self.form: Optional[Dict[str, Any]] = None

    # ── who may read this study ──────────────────────────────────────────────

    @property
    def visibility(self) -> str:
        """`public` or `restricted` — read from the STUDY, not from a config.

        It belongs in the document's header because it is a fact about the work
        (D2.2 §3.4: dissemination is a *validated* tier, in-progress is not), and
        a study that travels — a file somebody sends, a snapshot restored
        elsewhere — must carry its own answer rather than inherit whatever the
        new server happens to think.

        **Restricted is the default, and unknown reads as restricted.** The
        failure directions are not symmetric: a public study served behind a
        token annoys somebody, an in-progress study served without one publishes
        an interpretation nobody has finished making.
        """
        header = self.document.get("header")
        value = str((header or {}).get("visibility") or "").strip().lower()
        return "public" if value == "public" else "restricted"

    @property
    def is_public(self) -> bool:
        return self.visibility == "public"

    @property
    def embargo(self) -> Optional[str]:
        """The study's embargo, if it declares one — the room's temporal gate.

        `header.embargo` first because it is cheap and it is where a room-level
        embargo would be written; failing that, the graph-scope node the Catalog
        reads (DP-65), through the library, so the door and the listing cannot
        disagree about whether a study is still under embargo.

        Computed once per room instance and remembered: it walks the container,
        and a join is not the place to do that twice. A room that is dropped and
        rebuilt (`forget`) reads it again.
        """
        if self._embargo is not _UNREAD:
            return self._embargo
        header = self.document.get("header") or {}
        declared = header.get("embargo") or header.get("embargo_until")
        if declared:
            self._embargo = str(declared)
            return self._embargo
        try:
            from s3dgraphy.study import study_metadata
            self._embargo = study_metadata(self.document).get("embargo")
        except Exception as exc:  # an unreadable container declares no embargo…
            self._embargo = None
            # …and that is no longer silent (MICRO-DTC8): the gate's echo
            # (`rights_damage.observed`) finds it here and opens a fault
            self.embargo_error = exc
        return self._embargo

    # ── membership ───────────────────────────────────────────────────────────

    def join(self, connection_id: str, socket: Any, author: Optional[str],
             display: str = "", role: Any = None,
             dev_mode: bool = False, display_from: str = "",
             badges: Optional[List[Dict[str, Any]]] = None) -> Member:
        member = Member(connection_id=connection_id, author=author,
                        display=display or (author or "anon"), role=role,
                        dev_mode=dev_mode,
                        display_from=display_from or ("token" if display
                                                      else "id"),
                        badges=list(badges or []))
        self.members[connection_id] = member
        self.sockets[connection_id] = socket
        # È TORNATO: la riga «uscito» non deve restare accanto a lui presente,
        # o la stanza direbbe le due cose insieme.
        self.departed.pop(self._departure_key(member), None)
        return member

    def leave(self, connection_id: str) -> None:
        member = self.members.pop(connection_id, None)
        self.sockets.pop(connection_id, None)
        if member is not None:
            self._remember_departure(member)

    def presence(self) -> List[Dict[str, Any]]:
        return [m.as_presence() for m in self.members.values()]

    # ── il terzo stato ───────────────────────────────────────────────────────
    #
    # «C'è» e «non c'è mai stata» sono due bugie diverse, e finché `leave()`
    # cancellava e basta la stanza sapeva dire solo la seconda. Chi era seduto e
    # se n'è andato deve leggersi come **uscito alle 14:32**, non come qualcuno
    # che non è mai passato di qui.
    #
    # E IL RECINTO 3 REGGE LO STESSO. «La presenza è effimera: uscire la toglie e
    # non si scrive niente» parla dello STORE — che uno sguardo non è un fatto
    # sullo studio, e non deve finire nell'em.json. Queste righe vivono in
    # memoria, muoiono col processo e non arrivano a nessuno store: sono
    # esattamente effimere quanto il roster che stanno spiegando.

    def _departure_key(self, member: Member) -> str:
        """Per ORCID quando c'è, per connessione quando no.

        Per persona e non per socket: un client che si riconnette tre volte in
        un minuto è **una** persona che ha avuto problemi di rete, e tre righe
        direbbero di tre uscite che non ci sono state."""
        return member.author or f"conn:{member.connection_id}"

    def _remember_departure(self, member: Member) -> None:
        was_quiet = presence.is_quiet(member)
        self.departed[self._departure_key(member)] = {
            "author": member.author,
            "display": member.display,
            "role": getattr(member.role, "value", member.role),
            "can_write": bool(member.role is not None
                              and getattr(member.role, "can_write", False)),
            "left_at": now_iso(),
            # SE SE N'È ANDATO PARLANDO O TACENDO. Sono due uscite diverse: la
            # prima è una persona che ha chiuso, la seconda è una rete che ha
            # ceduto — e chi legge il roster agisce diversamente sulle due.
            "was_quiet": was_quiet,
            "last_seen": member.last_seen,
        }
        while len(self.departed) > presence.DEPARTED_KEPT:
            self.departed.pop(next(iter(self.departed)))

    def departures(self) -> List[Dict[str, Any]]:
        """Chi è uscito, il più recente per primo."""
        return sorted(self.departed.values(),
                      key=lambda e: e.get("left_at") or "", reverse=True)

    # ── the op-log ───────────────────────────────────────────────────────────

    def record(self, op: Dict[str, Any], graph_id: Optional[str] = None) -> None:
        # UN SOLO POSTO CONTA, ed è questo perché è l'unico che tutte e due le
        # vie di scrittura attraversano: il socket (`ws.py`) e la porta dei
        # connettori. Contare nei due chiamanti sarebbe stato due contatori che
        # si allontanano il giorno che ne arriva un terzo.
        #
        # B2 · …E IL GRAFO CON L'OPERAZIONE. Il grafo sta nella busta e non nel
        # corpo, e il registro teneva solo il corpo: un replay finiva nel grafo
        # attivo. La riga del registro porta adesso `graph_id`, il grafo in cui
        # l'operazione È ANDATA (risolto da `apply`, non quello dichiarato), e
        # il replay lo rimette nella busta (`replay_entry`).
        entry = dict(op)
        if graph_id:
            entry["graph_id"] = graph_id
        op = entry
        self.unsaved += 1
        self.oplog.append(op)
        if len(self.oplog) > OPLOG_LIMIT:
            del self.oplog[: len(self.oplog) - OPLOG_LIMIT]
        self.last_op_at = str(op.get("ts") or now_iso())
        # …E SUL DISCO, che è la sola metà che sopravvive a un riavvio.
        #
        # `at` è l'istante del SERVER e non il `ts` dell'operazione: il secondo
        # è l'orologio del client, onorato apposta perché una nota dettata alle
        # 10 e sincronizzata alle 18 porta le 10. Servono tutti e due, e per due
        # cose diverse — vedi `app/oplog.py`.
        #
        # Un registro che non scrive NON deve far fallire un'operazione che la
        # stanza ha già applicato: si annota e si continua, e chi legge
        # `/health` vede che quella stanza non sta tenendo la sua storia.
        if self.journal is not None:
            try:
                self.journal.append(op, at=now_iso())
            except Exception as exc:      # noqa: BLE001
                log.warning("the room %s could not journal an operation: %s",
                            self.room_id, exc)

    def replay_since(self, since: Optional[str]) -> List[Dict[str, Any]]:
        """The operations after `since` — what a late arrival missed.

        With no `since` the caller gets nothing: it is being handed the snapshot,
        which already contains everything, and replaying the log on top would
        only re-apply what is there (harmless, because the ops are idempotent,
        and pointless, which is the better reason not to).

        ── DUE MEMORIE, E SI SCEGLIE DA SOLA ───────────────────────────────

        La finestra in memoria copre il caso normale ed è immediata. Quando il
        cursore è più vecchio di quello che la finestra tiene — o quando la
        finestra è vuota perché il processo è appena ripartito — si legge il
        registro sul disco.

        Il confronto che decide è sul `ts` della PRIMA operazione in memoria:
        se il cursore è già dentro quella finestra, il disco non aggiungerebbe
        niente.
        """
        if not since:
            return []
        in_memoria = [op for op in self.oplog if str(op.get("ts") or "") > since]
        if self.journal is None:
            return in_memoria
        primo = str(self.oplog[0].get("ts") or "") if self.oplog else ""
        if primo and since >= primo:
            # il cursore cade dentro la finestra: il disco direbbe la stessa cosa
            return in_memoria
        return self.journal.since(since)

    def replay_entry(self, row: Dict[str, Any]) -> tuple:
        """Una riga del registro → `(corpo, graph_id)`, come il filo la vuole.

        B2 · LE RIGHE VECCHIE. Prima del 5 ottobre 2026 una riga non diceva il
        suo grafo. Misurato: si ricostruisce dal nodo che l'operazione tocca —
        un UUID sta in un grafo solo dello studio — e solo quando nessun grafo
        lo ha (un'operazione su un nodo poi compattato) resta il grafo attivo,
        che è dove il replay di allora l'avrebbe messa. Ricostruito alla
        lettura e non riscritto: il registro sul disco resta com'era.
        """
        body = _provenance_is_not_an_origin(
            {k: v for k, v in row.items() if k != "graph_id"}, self.room_id)
        graph_id = row.get("graph_id")
        if graph_id:
            return body, str(graph_id)
        return body, self._graph_of_old_row(body)

    def _graph_of_old_row(self, op: Dict[str, Any]) -> Optional[str]:
        graphs = self.document.get("graphs") or {}
        wanted = [str(op.get(k)) for k in ("node_id", "id", "source")
                  if op.get(k)]
        node = op.get("node")
        if isinstance(node, dict) and node.get("id"):
            wanted.insert(0, str(node["id"]))
        for node_id in wanted:
            for gid, section in graphs.items():
                if not isinstance(section, dict):
                    continue
                if any(str(n.get("id")) == node_id
                       for n in section.get("nodes") or []):
                    return str(section.get("graph_id") or gid)
                if any(str(e.get("id")) == node_id
                       for e in section.get("edges") or []):
                    return str(section.get("graph_id") or gid)
        return self._section_id(None)

    def read_since(self, since: Optional[str]) -> List[Dict[str, Any]]:
        """Le operazioni dopo `since`, **da leggere e non da rigiocare**.

        ════════════════════════════════════════════════════════════════════════
        ## PERCHÉ NON È `replay_since`

        Sono due usi dello stesso file e il confine è quello che `_two_memories`
        nomina: la parte di registro più vecchia di `compacted_upto` **non si
        rigioca** — rigiocarla è precisamente ciò che resusciterebbe un arco il
        cui tombstone è stato buttato — ma **si legge benissimo**. Chi ha fatto
        cosa, quando, in che ordine.

        `replay_since` serve al filo e si ferma dove il rifiuto del server si
        ferma. Questa serve al cruscotto, e arriva fin dove il registro arriva:
        `replay_reaches()`. Chiamarle allo stesso modo sarebbe l'invito a
        rigiocare la seconda.

        **Legge dal registro quando c'è**, e non dalla finestra in memoria: la
        finestra è 512 operazioni e si azzera a ogni riavvio, mentre la domanda
        «cosa è cambiato da quando non guardavo» è per definizione una domanda
        su un intervallo che il processo può non aver vissuto.
        """
        if not since:
            return []
        if self.journal is not None:
            return self.journal.since(since)
        return [op for op in self.oplog if str(op.get("ts") or "") > since]

    def replay_reaches(self) -> Optional[str]:
        """Fin dove indietro questa stanza sa guardare. `None` = non si sa.

        È il `ts` più vecchio che il registro tiene ancora, e serve al rifiuto:
        un cursore più vecchio non può ricevere un replay COMPLETO, e riceverne
        uno parziale sarebbe peggio del niente — il client crederebbe di essere
        allineato.
        """
        if self.journal is not None:
            piu_vecchio = self.journal.oldest()
            if piu_vecchio:
                return piu_vecchio
        return str(self.oplog[0].get("ts")) if self.oplog else None

    # ── the operations (the library does the work) ───────────────────────────

    def touch(self) -> None:
        """The document changed. Say so, once, where everything derived can see."""
        self.revision += 1

    def apply(self, op: Dict[str, Any], graph_id: Optional[str] = None) -> Dict[str, Any]:
        """Apply ONE operation to the working copy, through s3Dgraphy.

        Fence 2 in one line: the relay does not decide anything about the
        operation — `em.apply_op` does, with the same code the offline merge and
        EMStudio's own copy run. A stale operation comes back `applied: False`,
        and the relay does not re-broadcast it as if it were news.

        B1 · `graph_id` names the graph of the study the operation is for. None
        is the active graph (a client that does not name graphs: D-A); a name
        the study does not have is REFUSED with a sentence, never sent to the
        active graph. The answer carries `graph_id`, the graph it went to, which
        is what the log keeps and the fan-out names.
        """
        target = self._section_id(graph_id)
        if graph_id and target is None:
            return {"applied": False, "reason": unknown_graph_sentence(graph_id),
                    "code": UNKNOWN_GRAPH, "graph_id": graph_id}
        section = (self.document.get("graphs") or {}).get(target) if target else None
        if section is None:
            return {"applied": False, "reason": "no such graph in this room"}
        if _APPLY_TAKES_STUDY:
            result = em.apply_op(section, op, study=self.document)
        else:                                   # pragma: no cover — older pin
            result = em.apply_op(section, op)
        result["graph_id"] = str(section.get("graph_id") or target)
        if result.get("applied"):
            self.touch()
        return result

    # ── le posizioni (23 ott 2026) ───────────────────────────────────────────
    #
    # NON passano da `em.apply_op`, e non è una scorciatoia: una posizione non è
    # un'asserzione sul grafo. Nessun orologio di campo, nessun tombstone,
    # nessuna fusione — vince l'ultimo arrivato, che per un posto sulla tela è
    # la regola giusta (E.D., 23 ott: le posizioni della Matrix sono della
    # stanza, non di chi guarda). Stanno dove le tiene un em.json,
    # `graphs.<id>.layout` (`s3dgraphy.container.LAYOUT_KEY`): `positions` per la
    # Matrix, `group_spaces[<gruppo>]` per l'interno di un gruppo.
    #
    # E NON VANNO NEL REGISTRO. Il registro è ciò che si rigioca con
    # `em.apply_op`, e una riga di posizioni lì sarebbe un'operazione che
    # nessuna libreria sa applicare. Chi entra dopo le trova nell'istantanea,
    # che parte sempre prima del replay: il documento le porta già.

    def apply_layout(self, graph_id: Optional[str], space: str,
                     positions: Dict[str, Any], *, whole: bool = False,
                     swimlanes: Any = None, canvas: Any = None,
                     folded: Optional[Dict[str, Any]] = None,
                     groups: Any = None) -> Dict[str, Any]:
        """Scrivere le posizioni di UNO spazio nel layout di un grafo.

        `space` vuoto (`MATRIX_SPACE`) è la Matrix, `layout.positions`; un id di
        gruppo è il suo `layout.group_spaces[space]`. Una voce `None` toglie la
        posizione (torna la regola). `whole` sostituisce lo spazio intero: è
        «Ricalcola layout», e con la Matrix può portare `swimlanes` e `canvas`.

        **Solo nodi che il grafo ha.** Una voce per un id sconosciuto è
        scartata e detta (`dropped`), non scritta: un layout che nomina nodi
        che non esistono è un layout che nessuno sa più leggere. Dentro un
        gruppo un'istanza ha l'id `<maestro>##<gruppo>` (EMStudio,
        `paradata-view.instanceId`): conta il maestro.

        **I gruppi chiusi** (23 ott 2026, E.D.: tutto condiviso): `folded` è
        `{id: true | false}`, chiuso o aperto, accanto alle posizioni. Un
        gruppo del grafo va in `layout.folded_groups` (la lista che un em.json
        già tiene, ordinata); il gruppo che una vista fa per i paradati sciolti
        di un'unità (EMStudio, `implicit-pd:<id dell'unità>`: non è un nodo del
        documento, ed è CHIUSO se nessuno lo apre) va in
        `layout.open_implicit`, la lista degli aperti. Un id che il grafo non
        ha è scartato e detto, come per le posizioni. Aprire un gruppo lo apre
        a tutti: la stanza tiene l'ultimo che arriva.

        **I gruppi di layout** (29 dic 2026): `groups`, se c'è, è una lista di
        gruppi `{id, name, members, parent?, description?}` o `{id, dissolve:
        true}`, applicata GRUPPO PER GRUPPO da `apply_layout_groups` (le regole
        sono di s3Dgraphy). Si applica per prima: un id di gruppo di layout,
        anche nato in questo frame, vale come quello di un nodo in `positions`,
        in `folded` e come `space`. Un frame senza `groups` — `whole` compreso —
        lascia i gruppi dove sono. Una voce che non regge rifiuta il frame
        intero, e niente è scritto.
        """
        target = self._section_id(graph_id)
        if graph_id and target is None:
            return {"applied": False, "reason": unknown_graph_sentence(graph_id),
                    "code": UNKNOWN_GRAPH, "graph_id": graph_id}
        section = (self.document.get("graphs") or {}).get(target) if target else None
        if section is None:
            return {"applied": False, "reason": "no such graph in this room"}
        nodes = {str(n.get("id")) for n in section.get("nodes") or []
                 if isinstance(n, dict)}
        groups_after: Optional[List[Dict[str, Any]]] = None
        groups_changed: List[Dict[str, Any]] = []
        if groups is not None:
            try:
                groups_after, groups_changed = apply_layout_groups(section, groups)
            except LayoutGroupsRefused as refused:
                out = {"applied": False, "code": refused.code, "reason": refused.reason,
                       "graph_id": str(section.get("graph_id") or target)}
                if refused.group:
                    out["group"] = refused.group
                return out
            known_groups = {r["id"] for r in groups_after}
        else:
            known_groups = {str(r.get("id")) for r in
                            ((section.get("layout") or {}).get("groups") or [])
                            if isinstance(section.get("layout"), dict) and isinstance(r, dict)}
        nodes = nodes | known_groups
        if space and space not in nodes:
            return {"applied": False, "code": "unknown_space", "space": space,
                    "reason": f"the group {space!r} is not in this graph",
                    "graph_id": str(section.get("graph_id") or target)}
        accepted: Dict[str, Any] = {}
        dropped: List[str] = []
        folds: Dict[str, bool] = {}
        for key, closed in (folded or {}).items():
            key = str(key)
            node = key[len(IMPLICIT_VIEW_GROUP):] if key.startswith(IMPLICIT_VIEW_GROUP) else key
            if node not in nodes or not isinstance(closed, bool):
                dropped.append(key)
                continue
            folds[key] = closed
        for key, rect in (positions or {}).items():
            key = str(key)
            if key.split("##", 1)[0] not in nodes:
                dropped.append(key)
                continue
            if rect is None:
                accepted[key] = None
                continue
            clean = _rect(rect)
            if clean is None:
                dropped.append(key)
                continue
            accepted[key] = clean
        layout = section.setdefault("layout", {})
        if not isinstance(layout, dict):
            layout = section["layout"] = {}
        if groups_changed:
            if groups_after:
                layout["groups"] = groups_after
            else:
                layout.pop("groups", None)
        if folds:
            # DA DOVE SONO PARTITI i gruppi (`folded_from`), come `moved_from`
            # per le posizioni: ogni schermo calcola la vista della Matrix alla
            # porta su ciò che disegna, e un gruppo chiuso non si disegna. Chi
            # entra dopo la calcola su QUESTA base, come l'avevano gli altri, e
            # poi chiude e apre come loro. Misurato da EMStudio sul GT16: con la
            # vista calcolata sui gruppi già chiusi, 182 nodi su 1188 finivano
            # altrove. Un layout intero ricomincia da capo.
            if "folded_from" not in layout:
                layout["folded_from"] = {
                    "folded_groups": sorted(layout.get("folded_groups") or []),
                    "open_implicit": sorted(layout.get("open_implicit") or [])}
            closed_now = set(layout.get("folded_groups") or [])
            open_now = set(layout.get("open_implicit") or [])
            for key, closed in folds.items():
                if key.startswith(IMPLICIT_VIEW_GROUP):
                    (open_now.discard if closed else open_now.add)(key)
                else:
                    (closed_now.add if closed else closed_now.discard)(key)
            layout["folded_groups"] = sorted(closed_now)
            if open_now:
                layout["open_implicit"] = sorted(open_now)
            else:
                layout.pop("open_implicit", None)
        if not accepted and not whole and not folds:
            if groups_changed:
                self.unsaved += 1
                self.touch()
            return {"applied": bool(groups_changed), "positions": {}, "folded": {},
                    "groups": groups_changed, "dropped": dropped,
                    "graph_id": str(section.get("graph_id") or target)}
        if space:
            spaces = layout.setdefault("group_spaces", {})
            own = {} if whole else dict(spaces.get(space) or {})
        else:
            own = {} if whole else dict(layout.get("positions") or {})
        for key, rect in accepted.items():
            if rect is None:
                own.pop(key, None)
            else:
                own[key] = rect
        if space:
            if own:
                spaces[space] = own
            else:
                spaces.pop(space, None)
        else:
            # DA DOVE SONO PARTITI i nodi della Matrix mossi dopo l'ultimo
            # layout intero (`moved_from`, `None` = non aveva posto). Ogni
            # schermo disegna la Matrix con una vista calcolata sull'archivio:
            # chi entra dopo la calcola su QUESTA base, come l'avevano gli
            # altri, e poi sposta quei nodi. Misurato da EMStudio sul GT16: con
            # la vista calcolata sull'archivio già spostato, 7 nodi su 1188
            # finivano altrove. Un layout intero ricomincia da capo.
            if whole:
                layout.pop("moved_from", None)
                layout.pop("folded_from", None)
            else:
                moved = layout.setdefault("moved_from", {})
                before = layout.get("positions") or {}
                for key in accepted:
                    if key not in moved:
                        moved[key] = before.get(key)
            layout["positions"] = own
            if whole and isinstance(swimlanes, list):
                layout["swimlanes"] = swimlanes
            if whole and isinstance(canvas, dict):
                layout["canvas"] = canvas
        if accepted or whole or folds or groups_changed:
            # LAVORO NON TENUTO, come un'operazione: la rete dei salvataggi
            # (`keeping.py`) guarda questo numero, e una posizione che nessuno
            # salva sparisce al riavvio come una scheda.
            self.unsaved += 1
            self.touch()
        return {"applied": bool(accepted or whole or folds or groups_changed),
                "positions": accepted, "folded": folds, "groups": groups_changed,
                "dropped": dropped,
                "graph_id": str(section.get("graph_id") or target)}

    def _section_id(self, graph_id: Optional[str]) -> Optional[str]:
        """The key of the section an operation goes to, or None.

        Named → that graph, if the study has it (by key or by its `graph_id`),
        otherwise None: B1 refuses, it does not guess. Not named → the active
        graph, else the first."""
        graphs = self.document.get("graphs") or {}
        if graph_id:
            if graph_id in graphs:
                return graph_id
            for key, section in graphs.items():
                if isinstance(section, dict) and section.get("graph_id") == graph_id:
                    return key
            return None
        active = self.document.get("active_graph_id")
        if active and active in graphs:
            return active
        return next(iter(graphs), None)

    def _section(self, graph_id: Optional[str]) -> Optional[Dict[str, Any]]:
        key = self._section_id(graph_id)
        return (self.document.get("graphs") or {}).get(key) if key else None

    # ── snapshot + GC ────────────────────────────────────────────────────────

    def keeping(self) -> Dict[str, Any]:
        """Se questa stanza sta accumulando lavoro non tenuto, e quanto.

        Il numero che conta è `unsaved`, non `snapshot_at`: una data dice
        quand'è successa una cosa, un conteggio dice cosa c'è da perdere.

        `writers_present` distingue i due modi in cui una stanza può avere
        lavoro non salvato: qualcuno la sta scrivendo adesso (normale, e il
        differito la coprirà), oppure **non c'è più nessuno** e quel lavoro sta
        lì da solo — che è la forma in cui è sparita la scheda del 25 settembre.

        **E da stanotte un silenzioso non conta.** Vedi `writers_present` per
        la decisione e per il caso che la impone.
        """
        writers = self.writers_present()
        return {"unsaved_ops": self.unsaved,
                "snapshot_at": self.snapshot_at,
                "last_op_at": self.last_op_at,
                "writers_present": len(writers),
                # …e quanti ce n'erano prima di togliere i silenziosi. Il
                # confronto fra i due numeri È la risposta alla domanda «perché
                # questa stanza si sta salvando da sola se c'è ancora gente
                # dentro», e senza il secondo numero non si può dare.
                "writers_seated": sum(
                    1 for m in self.members.values()
                    if m.role is not None and getattr(m.role, "can_write", False)),
                # I client che si sono presi la responsabilità. Se sono TUTTI i
                # presenti che sanno scrivere, la rete si tira via; se ne arriva
                # uno che non dichiara, torna.
                "writers_saving_themselves": sum(1 for m in writers
                                                 if m.saves_itself),
                "at_risk": bool(self.unsaved) and not writers}

    def writers_present(self) -> List[Member]:
        """Chi sa scrivere **e si sente**.

        ════════════════════════════════════════════════════════════════════════
        LA DECISIONE, E IL CASO CHE LA IMPONE

        `KEEPER.emptied` scatta quando se ne va l'ultimo che sa scrivere, e
        `Keeper.covers` tira via la rete quando tutti i presenti che sanno
        scrivere dichiarano di salvarsi da soli. Tutte e due chiedono **chi c'è**,
        e finché la risposta comprendeva i silenziosi la stanza rispondeva di sì
        a una domanda che voleva dire un'altra cosa: non «quanti socket sono
        aperti», ma **da quanti mi posso aspettare un `request_save`**.

        Da un silenzioso non ci si aspetta niente, e il caso in cui la
        differenza fa danno è preciso: un client che ha dichiarato
        `saves_itself` e si congela. Il trasporto non lo toglierà — una scheda
        del browser congelata risponde ai PONG lo stesso, misurato — quindi
        `covers()` resterebbe falso per sempre, la rete resterebbe tirata via
        per sempre, e la sua scheda resterebbe non salvata **per sempre**. È la
        forma del 25 settembre, con un socket ancora aperto sopra.

        Sbagliare da questa parte costa un salvataggio in più (0,6–26 ms
        misurati); sbagliare dall'altra costa una scheda.
        """
        return [m for m in self.members.values()
                if m.role is not None and getattr(m.role, "can_write", False)
                and not presence.is_quiet(m)]

    def gc_watermark(self) -> Optional[str]:
        """The instant every connected member has been brought past.

        The safety argument for compaction, and the reason it is a MINIMUM: a
        member still catching up may yet be sent an operation older than the
        others have seen, and compacting past that point would let a late
        operation win against a fallback instead of against the real clock.

        With nobody connected there is nothing to protect — but nothing to
        promise either: an absent client can come back with an old op-log, which
        this cannot know about. That is the declared limit of GC at this stage.

        ════════════════════════════════════════════════════════════════════════
        E I SILENZIOSI NON CONTANO — ma la ragione non è quella che sembrava.

        Il difetto atteso era «un silenzioso resta nella lista e trattiene la
        compattazione finché tace». **Misurato prima di toccare niente, era
        falso**, e il perché è peggio: `_fanout` muoveva il watermark quando
        SPEDIVA e `_send` inghiottiva l'errore, quindi un socket rotto veniva
        **accreditato di consegne mai avvenute** — e chi taceva finiva col
        watermark più nuovo di tutti, mentre a trattenere il GC era l'autore
        che non manda `ack` (misura del 30 settembre: chi tace 10:00:02Z, chi
        parla 19:34:43Z).

        Riparato il credito falso in `ws.py::_fanout`, il difetto atteso diventa
        reale: un socket che non riceve più tiene il suo watermark fermo
        all'ultima consegna vera, ed è lì che la compattazione si pianta. Questa
        riga lo toglie.

        **PERCHÉ È SICURO.** L'argomento del minimo protegge chi *sta ancora
        arrivando*. Un silenzioso non sta arrivando: o è in galleria e non
        riceve niente, o è congelato e non applica niente. Compattare oltre il
        suo punto è sicuro perché la guardia del rientro esiste già — se torna
        con una base più vecchia di `compacted_upto`, `_replay_plan` gli nega la
        riproduzione (`unsafe`) e gli dà lo snapshot intero. La compattazione si
        appoggia alla guardia scritta ieri notte, e le due cose si compongono
        invece di annullarsi.
        """
        marks = [m.watermark for m in self.members.values()
                 if m.watermark and not presence.is_quiet(m)]
        if not marks:
            return None
        return min(marks)

    def snapshot(self, store: SnapshotStore, *, gc: bool = True) -> Dict[str, Any]:
        """Write the room to the durable store, compact, and truncate the log.

        The order matters: compaction happens on the working copy BEFORE the
        write, so the snapshot is the compacted one and a restart does not
        resurrect the bookkeeping that was just settled.
        """
        if self.retired is not None:
            # MICRO-RIP2: una copia congedata da una riparazione non scrive.
            # Detto e non sollevato: chi salva (il differito, un'uscita) non
            # deve morire per questo, e il debito resta com'è — non è pagato.
            log.warning("room %s: a working copy retired by a repair (%s) was "
                        "asked to save, and did not", self.room_id,
                        self.retired.get("at"))
            return {"at": None, "retired": dict(self.retired), "compaction": {},
                    "gc_watermark": self.compacted_upto,
                    "oplog": len(self.oplog), "stats": {}}
        report: Dict[str, Any] = {}
        before = self.gc_watermark()
        if gc and before:
            # fence 2 again: the GC rule is s3Dgraphy's, invoked from here
            report = em.compact(self.document, before_ts=before)
            # …and the point is REMEMBERED, because a client that was away has to
            # be able to ask "is my history still worth anything here?"
            self.compacted_upto = before
            # …e ricordato SUL DISCO, perché da stanotte il registro sopravvive
            # al riavvio e la guardia che lo protegge deve sopravvivere con lui.
            if self.journal is not None:
                try:
                    self.journal.mark_compacted(
                        before, at=now_iso(),
                        dropped=(report or {}).get("total"))
                except Exception as exc:      # noqa: BLE001
                    log.warning("the room %s could not journal its compaction "
                                "point: %s", self.room_id, exc)
        store.put(self.room_id, self.document)
        self.snapshot_at = now_iso()
        # …e il debito è pagato. Azzerato DOPO `store.put`: se la scrittura
        # solleva, il contatore deve continuare a dire la verità.
        self.unsaved = 0
        if gc and before:
            # the log up to the watermark is now inside the snapshot
            #
            # `gc and`, dal 2026-09-26, e non solo `before`: TAGLIARE SENZA
            # COMPATTARE È PERDERE PER NIENTE. Il registro è il buffer di
            # riproduzione per chi rientra; troncarlo fino a un punto a cui il
            # documento non si è ancora assestato butta la storia senza
            # incassare lo spazio. Le due cose sono un atto solo, e adesso lo
            # sono anche nel codice.
            #
            # Serve al salvataggio differito, che passa `gc=False`: quello è
            # DURATA, non compattazione (vedi `app/keeping.py`).
            self.oplog = [op for op in self.oplog if str(op.get("ts") or "") > before]
        return {"at": self.snapshot_at, "compaction": report,
                "gc_watermark": self.compacted_upto,
                "oplog": len(self.oplog),
                "stats": em.crdt_stats(self.document)}


# ── the room as a DURABLE, THIN descriptor ───────────────────────────────────
#
# Until now a room WAS a container: `room_id` was the snapshot key, and a room
# that nobody had written did not exist at all. That is enough for a relay and not
# enough for a workspace — you cannot name a room, list it, invite somebody to it,
# or have it hold two studies in progress.
#
# So a room gets a record. Two properties, and they are the whole design:
#
# **DURABLE** — it exists before anybody connects and after everybody leaves. A
# room is a place, and a place that only exists while somebody is standing in it
# is a meeting, not a room.
#
# **THIN** — `{room_id, title, container_refs, created_by, created_at}` and
# nothing else. Every heavy thing stays where it already lives: the graph in the
# em.json containers, the bytes in the object store, the rights in the DTC corpus. The
# register is a small table, not a second truth. The day it starts carrying a
# copy of something the container already says, it becomes a thing to keep in
# step, and the copy will be the one somebody reads.
#
# **A room REFERENCES containers; it is not one.** `container_refs` is a LIST
# because a workspace holds what is in progress — several containers being worked
# towards one publication — while a *study* is the published, citable unit the
# Catalog lists. Different stages of the same lifecycle, and collapsing them
# would mean either a workspace you cannot cite or a citation that keeps moving.
#
# **Membership is NOT stored here.** Reading a descriptor answers with `members`,
# and that list is PROJECTED from the ACL (`access.py`) every time. Writing it
# into the record would make two places able to disagree about who may write,
# which is the one question that must have a single answer. The record holds what
# only it knows.

class RoomInTrash(Exception):
    """Una stanza nel cestino non si apre: né una sessione né una lettura.
    Il modulo principale la traduce in 410, il socket in una chiusura detta."""

    def __init__(self, room_id: str, trashed_at: str):
        super().__init__(room_id)
        self.room_id = room_id
        self.trashed_at = trashed_at


class RoomUnreadable(Exception):
    """A room whose document will not open (MICRO-DTC8, point 3): the store
    raised, or the bytes are not a document. Raised by `RoomRegistry.get` IN
    PLACE of the store's own exception (which stays as `__cause__`), so that the
    door can say it in a way a client RECOGNISES — distinct from the network
    (the socket drops, 1006/1011) and from permissions (4401/4403, 401/403):
    the socket sends `room_unreadable` and closes with 4503, the HTTP routes
    answer 503 with `X-EM-Room-Unreadable: true`. Whoever may repair it (the
    node's operator, a manager of the room) is told so, and where."""

    def __init__(self, room_id: str, cause: BaseException):
        super().__init__(f"the room {room_id!r} does not open: "
                         f"{type(cause).__name__}")
        self.room_id = room_id
        self.cause = cause


#: A room with no descriptor is not an error: every room that existed before this
#: record did is exactly that, and it must keep working. `implicit()` is what it
#: means — one container, named after the room, nothing declared.
@dataclass
class RoomDescriptor:
    """The durable, thin record of one room."""

    room_id: str
    title: str = ""
    #: 1..N containers this room works on. The FIRST that has a snapshot is the
    #: live document (see `RoomRegistry.get`); the rest are declared and carried.
    #: Multi-container editing in one session is a follow-up — the list is the
    #: data model for it, not the implementation of it.
    container_refs: List[str] = field(default_factory=list)
    created_by: Optional[str] = None
    created_at: str = field(default_factory=now_iso)
    #: When an operator ARCHIVED it. A room is never deleted by a policy: an
    #: orphan is reported and, at most, marked — a workspace that vanished
    #: because a container was moved is a data loss nobody consented to.
    archived_at: Optional[str] = None
    #: IL CESTINO (E.D., 31 ott 2026: «cestino di 30 giorni»). Quando la
    #: stanza è stata messa nel cestino, e da chi. Una stanza nel cestino non
    #: si apre e non si elenca fra le tue; tutto quello che era resta dov'era,
    #: e chi l'ha messa lì (o l'operatore) la può riprendere. Dopo
    #: `trash.TRASH_DAYS` giorni la vuota il nodo; prima, solo una persona.
    trashed_at: Optional[str] = None
    trashed_by: Optional[str] = None
    #: True when this record was invented on the fly for a room that predates the
    #: register. Never written to the store: it says "nobody declared this".
    implicit: bool = False

    @classmethod
    def implicit_for(cls, room_id: str) -> "RoomDescriptor":
        return cls(room_id=room_id, title=room_id, container_refs=[room_id],
                   implicit=True)

    @classmethod
    def from_dict(cls, raw: Dict[str, Any]) -> "RoomDescriptor":
        refs = raw.get("container_refs") or []
        if isinstance(refs, str):              # a single ref, written by hand
            refs = [refs]
        room_id = str(raw.get("room_id") or "")
        return cls(
            room_id=room_id,
            title=str(raw.get("title") or room_id),
            container_refs=[str(r) for r in refs if str(r)] or [room_id],
            created_by=(str(raw["created_by"])
                        if raw.get("created_by") else None),
            created_at=str(raw.get("created_at") or now_iso()),
            archived_at=(str(raw["archived_at"])
                         if raw.get("archived_at") else None),
            trashed_at=(str(raw["trashed_at"])
                        if raw.get("trashed_at") else None),
            trashed_by=(str(raw["trashed_by"])
                        if raw.get("trashed_by") else None))

    def as_dict(self) -> Dict[str, Any]:
        """What goes to the store — and `members` is deliberately not in it."""
        return {"room_id": self.room_id, "title": self.title,
                "container_refs": list(self.container_refs),
                "created_by": self.created_by, "created_at": self.created_at,
                "archived_at": self.archived_at,
                # il segno del cestino c'è solo quando c'è: il record resta
                # magro per tutte le stanze che nel cestino non sono
                **({"trashed_at": self.trashed_at, "trashed_by": self.trashed_by}
                   if self.trashed_at else {})}

    @property
    def primary_ref(self) -> str:
        """The container the live document comes from. A room with one ref — every
        room that existed before this record — resolves to exactly what it did."""
        return self.container_refs[0] if self.container_refs else self.room_id


# The stores for these records live in `store.py`, with the snapshot store —
# `RoomStore` / `room_store_from_env`, imported above. Not here: this module is
# fenced off from the filesystem on purpose (`ws.py` and `rooms.py` never open a
# file; the relay writes through an interface), and a test says so out loud.


class RoomGraphTaken(Exception):
    """A room cannot come back onto a graph that found another home meanwhile.

    Raised by `RoomRegistry.archive(..., archived=False)`. It is a DOMAIN error
    and not an HTTP one on purpose — this module does not know FastAPI, and the
    one place that translates it into a 409 lives in `main.py`.

    WHY IT LIVES IN `archive` AND NOT IN THE ENDPOINTS: two doors call archive
    today (a room's own owner, and an operator on the node console) and a third
    is a plausible afternoon's work. A check written in both is a check the third
    one will not have; a check written HERE is one the third one inherits without
    knowing it exists.
    """

    def __init__(self, room_id: str, graph: str, taken_by: str) -> None:
        self.room_id = room_id
        self.graph = graph
        self.taken_by = taken_by
        super().__init__(f"{room_id!r} cannot return to {graph!r}: "
                         f"{taken_by!r} is live on it")


def _gate_reads(document: Dict[str, Any]) -> None:
    """Raises if the asset gate could not read this document: the same walk the
    digest index makes of it (MICRO-DTC6, a revision offered for restore must
    be one the gate can read)."""
    from .digest_index import _scan
    _scan(document)


class RoomRegistry:
    """The rooms this instance owns.

    Sticky by design: one instance owns a room. The seam for horizontal scaling
    is `get`/`broadcast` — a multi-replica deployment would resolve a room
    through a shared op-log instead of this dict. Not tonight (see the module
    docstring), and not precluded.
    """

    def __init__(self, store: SnapshotStore,
                 rooms_store: Optional[RoomStore] = None):
        self.store = store
        #: the durable register. Its own store, beside the others, for the reason
        #: `access.py` gives: a room's title and its containers are operational
        #: facts, and they do not belong inside the study.
        self.rooms_store: RoomStore = (rooms_store if rooms_store is not None
                                       else room_store_from_env())
        self._rooms: Dict[str, Room] = {}
        self._lock = asyncio.Lock()
        #: THE ROOMS THAT DO NOT READ (MICRO-DTC6): a failed read opens a fault
        #: the operator sees, a read that works again closes it. Per registry,
        #: so a registry built on another store has its own.
        from .room_faults import RoomFaults
        #: MICRO-RIP2 · fin dove una riparazione ha reso le storie dei client
        #: inservibili: una copia riaperta dopo la riparazione parte con questo
        #: punto di compattazione (se il registro non ne ha uno più nuovo), così
        #: chi torna con una storia di prima riceve lo snapshot e non la
        #: riproduzione. Il registro sul disco lo tiene anche lui
        #: (`Journal.mark_compacted`); questo copre lo store in memoria.
        self.repaired_upto: Dict[str, str] = {}
        #: CHE COSA FARE DI UNA COPIA DI LAVORO APPENA COSTRUITA (allineamento
        #: alla dev253): None è `ws.settle_form`, la conversione e il verdetto.
        self.on_open: Optional[Any] = None
        self.faults = RoomFaults(store, title_of=self._title_of,
                                 readable=_gate_reads)

    def _title_of(self, room_id: str) -> str:
        return self.descriptor(room_id).title

    # ── the durable register ────────────────────────────────────────────────

    def descriptor(self, room_id: str) -> RoomDescriptor:
        """This room's record — or the IMPLICIT one for a room that predates the
        register. Never None: every room this relay can open is describable, and
        a caller that had to handle "no record" would end up inventing one badly.
        Ask `.implicit` when the difference matters."""
        raw = self.rooms_store.get(room_id)
        if not raw:
            return RoomDescriptor.implicit_for(room_id)
        record = RoomDescriptor.from_dict({**raw, "room_id": room_id})
        return record

    def declare(self, descriptor: RoomDescriptor) -> RoomDescriptor:
        """Write a record. The only way a room becomes explicit."""
        descriptor.implicit = False
        self.rooms_store.put(descriptor.room_id, descriptor.as_dict())
        return descriptor

    def create(self, room_id: str, *, title: str = "",
               container_refs: Optional[List[str]] = None,
               created_by: Optional[str] = None) -> RoomDescriptor:
        """Declare a room. It exists from this moment — empty, listable, with no
        snapshot and nobody connected, which is the whole point of the record."""
        refs = [str(r) for r in (container_refs or [room_id]) if str(r)]
        return self.declare(RoomDescriptor(
            room_id=room_id, title=title or room_id,
            container_refs=refs or [room_id], created_by=created_by))

    def room_already_on(self, primary: str,
                        *, except_room: str = "") -> Optional[str]:
        """Which DECLARED room already has `primary` as its live graph, if any.

        **«Una stanza, un grafo vivo; un grafo vivo, una stanza»** — the design
        note of 5 September 2026 puts it among the rules that do not negotiate,
        and until now nothing enforced it. Measured on the dev stack, 6 September:

            POST /v1/rooms {room_id: amb-a}                        → 201
            POST /v1/rooms {room_id: amb-b, container_refs:[amb-a]} → 201

        …and the consequence, measured rather than reasoned about: room `amb-b`
        OPENED `amb-a`'s graph, both rooms accepted their own operations, both
        saved, and the store ended with two files — `amb-a.em.json` and
        `amb-b.em.json` — each declaring to hold the graph **`amb-a`**, with
        divergent contents and nothing saying which one is it. Not «two tables,
        one file» but a FORK THAT NEVER DECLARED ITSELF, which is the worse
        shape: a fork is legal when it says so, and the note says exactly that.

        THE PRIMARY REFERENCE is what this tests, because it is what becomes the
        room's live document (`primary_ref`). A second reference is a pointer the
        session does not edit, and forbidding those would forbid the multi-container
        record this class exists for.

        WHAT IT DOES NOT CATCH, declared rather than papered over: a container
        that no room DECLARED but that is openable under its own name (every
        pre-register room is exactly that — implicit, named after itself). A new
        room whose primary is such a container still makes a second table on it.
        Closing that means deciding whether `POST /v1/rooms {container_refs: [X]}`
        is ever legal for an existing X, which is the «fork» verb the note leaves
        to its own design note — so it is named here, not guessed at.
        """
        for room in self.declared():
            if (room.room_id == except_room or room.archived_at
                    or room.trashed_at):
                continue
            if room.primary_ref == primary:
                return room.room_id
        return None

    def containers(self) -> Optional[set]:
        """The containers the snapshot store holds, asked once — or None when the
        store cannot enumerate (then `has_container` asks one by one)."""
        listing = getattr(self.store, "rooms", None)
        return set(listing()) if callable(listing) else None

    def has_container(self, room_id: str,
                      known: Optional[set] = None) -> bool:
        """Whether the store holds a container under this name."""
        if known is not None:
            return room_id in known
        return self.store.get(room_id) is not None

    def listable_implicit(self, room_id: str,
                          known: Optional[set] = None) -> bool:
        """Whether a room with no record may be listed as IMPLICIT.

        **Only when its container exists, and never when a record exists.**
        Measured on the dev node, 5 October 2026: `GET /v1/rooms` brought back
        42 rooms as implicit, 38 of them with no container — rooms that had only
        an ACL, written by the door when somebody (a smoke, a wrong name) asked
        for them, many of them test rooms the person had just archived. An
        implicit room is a container that predates the register: without the
        container there is nothing to describe, and listing it invents a room.
        A room with a record — archived or not — is declared, and it comes back
        as what its record says, never as implicit."""
        if self.rooms_store.get(room_id):
            return False
        return self.has_container(room_id, known)

    def declared(self) -> List[RoomDescriptor]:
        """Every DECLARED room, by id — the register, enumerated. Rooms that only
        exist as a snapshot are not in here: they were never declared, and
        inventing entries for them would make the register a guess."""
        return [self.descriptor(room_id) for room_id in self.rooms_store.ids()]

    def archive(self, room_id: str, *, archived: bool = True,
                at: Optional[str] = None) -> RoomDescriptor:
        """Mark a room archived — or bring it back. **Never a deletion.**

        The policy the prompt for this work asked for, and the reason it is a
        flag and not a `del`: a workspace goes quiet for a season (a dig is
        seasonal), and a container gets moved or renamed by somebody tidying up.
        Neither is consent to lose the record of what the room was, who made it
        and what it pointed at. An archived room is still listed, still says its
        title, and still reports its missing references — it is just marked, and
        somebody can un-mark it.

        Deletion, if it is ever wanted, is a separate act with a separate name and
        a confirmation, not the tail end of a garbage collector.
        """
        descriptor = self.descriptor(room_id)
        # ── AND THE QUESTION BELONGS TO THE RETURN, NOT ONLY TO THE DEPARTURE ──
        #
        # `room_already_on` is asked when a room is BORN and never when a room
        # COMES BACK — and coming back is the entire reason archiving is a mark
        # and not a deletion. Measured on the dev stack, five legal calls, no
        # forcing:
        #
        #     POST /v1/rooms {probe-c1}                        → 201
        #     POST /v1/rooms {probe-c3, refs:[probe-c1]}        → 409  ✓
        #     POST /v1/rooms/probe-c1/archive {archived:true}   → 200
        #     POST /v1/rooms {probe-c3, refs:[probe-c1]}        → 201  ← through
        #     POST /v1/rooms/probe-c1/archive {archived:false}  → 200
        #
        # …and two live rooms on one live graph, which is exactly the shape the
        # 409 exists to refuse. Reproduced again from the other end: an ARCHIVED
        # room pointed at a live room's graph came back with a 200, and the store
        # then had `['probe-c3', 'probe-c1']` both live on `probe-c1`.
        #
        # THE SKIP ON `archived_at` STAYS. Removing it would make the archive a
        # permanent lock on a graph, and the archive exists to let a season end —
        # «a workspace goes quiet for a season (a dig is seasonal)», says the
        # docstring above, which is the same sentence that explains why a
        # sleeping room's graph must not be reassigned under it. The exception and
        # its refutation were already in this class.
        if not archived and descriptor.archived_at:
            taken = self.room_already_on(descriptor.primary_ref,
                                         except_room=room_id)
            if taken:
                raise RoomGraphTaken(room_id, descriptor.primary_ref, taken)
        descriptor.archived_at = (at or now_iso()) if archived else None
        return self.declare(descriptor)

    def trash(self, room_id: str, *, by: Optional[str] = None,
              at: Optional[str] = None) -> RoomDescriptor:
        """Nel cestino: un segno sul registro, nient'altro si muove.

        Una stanza che non aveva un registro (implicita, nata prima del
        registro) ne riceve uno adesso, perché il segno ha bisogno di un posto.
        La copia di lavoro in memoria la chiude chi chiama, che sa se c'è
        qualcuno dentro."""
        descriptor = self.descriptor(room_id)
        descriptor.trashed_at = at or now_iso()
        descriptor.trashed_by = by
        self._rooms.pop(room_id, None)
        return self.declare(descriptor)

    def restore(self, room_id: str) -> RoomDescriptor:
        """Fuori dal cestino, com'era: archiviata se lo era già prima."""
        descriptor = self.descriptor(room_id)
        if descriptor.trashed_at and not descriptor.archived_at:
            taken = self.room_already_on(descriptor.primary_ref,
                                         except_room=room_id)
            if taken:
                raise RoomGraphTaken(room_id, descriptor.primary_ref, taken)
        descriptor.trashed_at = None
        descriptor.trashed_by = None
        return self.declare(descriptor)

    def trashed(self) -> List[RoomDescriptor]:
        """Le stanze nel cestino, dalla più vecchia."""
        return sorted((d for d in self.declared() if d.trashed_at),
                      key=lambda d: (d.trashed_at or "", d.room_id))

    def orphans(self) -> List[RoomDescriptor]:
        """Declared rooms pointing at containers the store does not have.

        The GC's *report*, which is all a GC gets to be here: it names what is
        dangling and leaves the decision to a person (`archive`). A sweep that
        removed them would be a policy nobody wrote down, executed on a schedule.
        """
        return [d for d in self.declared() if self.missing_refs(d)]

    def missing_refs(self, descriptor: RoomDescriptor) -> List[str]:
        """Which of this room's containers the snapshot store does not have.

        REPORTED, never raised. A room pointing at a container somebody moved is a
        real state — the workspace still exists, its title is still meaningful,
        and the honest answer to "open it" is a sentence about the missing
        reference rather than a 500 or an empty document pretending to be the
        study.
        """
        return [ref for ref in descriptor.container_refs
                if self.store.get(ref) is None]

    async def get(self, room_id: str) -> Room:
        async with self._lock:
            room = self._rooms.get(room_id)
            if room is not None:
                return room
            # The document comes from the room's PRIMARY container reference —
            # which for every room that predates the register is the room id
            # itself, so a one-container room resolves exactly as it always did.
            descriptor = self.descriptor(room_id)
            if descriptor.trashed_at:
                # nel cestino: niente copia di lavoro, né per scrivere né per
                # leggere — riaprirla qui la rimetterebbe in vita di nascosto
                raise RoomInTrash(room_id, descriptor.trashed_at)
            snapshot = None
            try:
                for ref in descriptor.container_refs or [room_id]:
                    snapshot = self.store.get(ref)
                    if snapshot is not None:
                        break
                document = (deep_copy(snapshot) if snapshot
                            else _empty_container(room_id, descriptor.title))
            except Exception as exc:
                # nothing kept: the next read asks the store again, and the
                # first one that works closes the fault (MICRO-DTC6)
                self.faults.failed(room_id, exc, origin="store")
                # …and the door can say it (MICRO-DTC8, point 3)
                raise RoomUnreadable(room_id, exc) from exc
            # IL REGISTRO ACCOMPAGNA IL DOCUMENTO: sta accanto agli snapshot, e
            # non c'è quando lo store è in memoria (vedi `oplog.journal_for`).
            room = Room(room_id, document, journal=journal_for(self.store, room_id))
            mark = self.repaired_upto.get(room_id)
            if mark and (not room.compacted_upto or room.compacted_upto < mark):
                room.compacted_upto = mark
            # LA STANZA CONVERTE QUANDO APRE (allineamento alla dev253): prima
            # che chiunque la veda, senza `await` in mezzo. Il lavoro è di
            # `ws.settle_form`, che applica, registra e tiene: qui si chiede
            # soltanto. Un errore non impedisce l'apertura (lo dice lei).
            (self.on_open or _settle_form)(room, self.store)
            self._rooms[room_id] = room
            self.faults.read(room_id, origin="store")
            return room

    def exists(self, room_id: str) -> bool:
        """Whether there is a room here to READ: live, declared, or a container
        in the store (a room that predates the register). Nothing is opened."""
        if room_id in self._rooms:
            return True
        descriptor = self.descriptor(room_id)
        if descriptor.trashed_at:
            return False                    # nel cestino: non c'è da leggere
        if not descriptor.implicit:
            return True
        return self.has_container(room_id)

    async def find(self, room_id: str) -> Optional[Room]:
        """`get` for a READ: the room if it exists (opened as `get` opens it),
        else None — and nothing kept.

        Measured on 15 Oct 2026 (s3Dgraphy, room-import, phase C): a HEAD on an
        asset of a room not created yet went through `get`, which built an
        empty working copy and KEPT it. The `POST /v1/rooms` that followed wrote
        the sections into the store, the live copy stayed empty, every seeding
        op was refused («the graph … is not in this study»), and at shutdown
        the empty copy was saved over the sections. A read must not be the
        birth of a room: only a write (`get`: a session, a seed) opens one."""
        try:
            there = self.exists(room_id)
        except Exception as exc:
            self.faults.failed(room_id, exc, origin="store")
            raise
        if not there:
            return None
        return await self.get(room_id)

    def peek(self, room_id: str) -> Optional[Room]:
        return self._rooms.get(room_id)

    def forget(self, room_id: str) -> None:
        """Drop the working copy. The next join rebuilds it from the store —
        which is the property that makes this state a cache and not a home."""
        self._rooms.pop(room_id, None)

    def rooms(self) -> List[str]:
        return sorted(self._rooms)


def _settle_form(room: Room, store: SnapshotStore) -> None:
    """`ws.settle_form`, importato quando serve: `ws` importa questo modulo."""
    from .ws import settle_form
    settle_form(room, store)


# ── i gruppi di layout nella stanza (29 dic 2026) ───────────────────────────
#
# Un gruppo di layout (BLOCCHI, FUSTI) tiene insieme dei nodi sullo schermo e
# non afferma niente: vive in `graphs.<id>.layout.groups`, non nel grafo
# (s3Dgraphy, SPEC-1.2-ED §2.6). Le regole — un nodo in un gruppo solo, un
# genitore che c'è e non chiude un cerchio, un nome, un id che non è di un nodo
# — sono di `s3dgraphy.layout_groups`, e QUI NON SE NE SCRIVE UNA COPIA: la
# stanza tiene il documento come dizionario, e alla libreria si dà un grafo
# finto che ha solo quello che le sue funzioni leggono (i nodi con il loro id e
# il predicato delle tombe, `graph.layout_groups`). Costruire un `Graph` vero
# per un raggruppamento costerebbe quanto aprire il file.
#
# GRUPPO PER GRUPPO (E.D., 29 dic 2026): la voce `groups` di un frame non è
# «tutti i gruppi di questa Matrix» ma «questi gruppi sono fatti così». Si
# toccano solo i gruppi nominati; sciogliere va detto (`{"id", "dissolve":
# true}`), perché il silenzio non vuol dire che il gruppo non c'è più.

class _LayoutNode(dict):
    """Un nodo del documento come lo leggono le funzioni dei gruppi di layout:
    il payload (per il predicato delle tombe) con `node_id` e `name`."""

    def __init__(self, payload: Dict[str, Any]):
        super().__init__(payload)
        self.node_id = str(payload.get("id"))
        self.name = payload.get("name")


class _LayoutGraph:
    """Quello che `s3dgraphy.layout_groups` legge di un grafo, e niente altro."""

    def __init__(self, section: Dict[str, Any]):
        self.nodes = [_LayoutNode(n) for n in section.get("nodes") or []
                      if isinstance(n, dict) and n.get("id") is not None]
        self._by_id = {n.node_id: n for n in self.nodes}
        self.layout_groups: Optional[List[Dict[str, Any]]] = None

    def find_node_by_id(self, node_id: str) -> Optional[_LayoutNode]:
        return self._by_id.get(node_id)


class LayoutGroupsRefused(ValueError):
    """La voce `groups` di un frame non si applica: niente del frame è scritto.
    `code` è `layout_malformed` (la forma del messaggio) o
    `layout_group_refused` (una regola della libreria); `group` l'id in causa."""

    def __init__(self, code: str, reason: str, group: Optional[str] = None):
        super().__init__(reason)
        self.code, self.reason, self.group = code, reason, group


def apply_layout_groups(section: Dict[str, Any], frame_groups: Any
                        ) -> tuple:
    """La voce `groups` di un frame applicata ai gruppi di `section`, su copie.

    → `(dopo, cambiati)`: `dopo` la lista intera dei gruppi come la scrive la
    libreria, `cambiati` quello che è da dire agli altri — il record intero di
    ogni gruppo nuovo o cambiato (anche uno che il frame non nomina, perché un
    nodo ne è uscito per entrare in un gruppo nominato) e `{"id", "dissolve":
    true}` per ogni gruppo che non c'è più. Il documento NON è toccato: lo
    scrive chi chiama, solo se tutto regge. Rifiuta con `LayoutGroupsRefused`.

    Ordine: prima gli scioglimenti, poi i gruppi (nuovi o cambiati) senza
    genitore, poi i genitori — così un frame può creare un gruppo dentro un
    altro che crea nello stesso frame. Un record è il gruppo INTERO: un
    `parent` o una `description` che mancano non ci sono più. Un nodo che sta
    in un altro gruppo SI SPOSTA (`move=True`): vince l'ultimo che arriva,
    come per le posizioni, e il gruppo che l'ha perso è fra i `cambiati`.
    """
    from s3dgraphy import layout_groups as lg

    if not isinstance(frame_groups, list):
        raise LayoutGroupsRefused(
            "layout_malformed", "groups is a list of layout groups, "
            "{id, name, members, parent?, description?} or {id, dissolve: true}")
    for rec in frame_groups:
        if not isinstance(rec, dict) or not isinstance(rec.get("id"), str) \
                or not rec["id"]:
            raise LayoutGroupsRefused(
                "layout_malformed", "every layout group in groups has an id, a "
                "non-empty string")
        if rec.get("dissolve") is True:
            continue
        members = rec.get("members", [])
        if not isinstance(members, list) or not all(isinstance(m, str) for m in members):
            raise LayoutGroupsRefused(
                "layout_malformed", f"the members of the layout group {rec['id']!r} "
                f"are a list of node ids", rec["id"])
        for key in ("name", "description"):
            if key in rec and rec[key] is not None and not isinstance(rec[key], str):
                raise LayoutGroupsRefused(
                    "layout_malformed", f"the {key} of the layout group "
                    f"{rec['id']!r} is a string", rec["id"])
        if rec.get("parent") is not None and not isinstance(rec["parent"], str):
            raise LayoutGroupsRefused(
                "layout_malformed", f"the parent of the layout group {rec['id']!r} "
                f"is the id of another layout group", rec["id"])
    ids = [r["id"] for r in frame_groups]
    if len(ids) != len(set(ids)):
        twice = next(i for i in ids if ids.count(i) > 1)
        raise LayoutGroupsRefused(
            "layout_malformed", f"the layout group {twice!r} is named twice in "
            f"the same frame", twice)

    graph = _LayoutGraph(section)
    layout = section.get("layout") if isinstance(section.get("layout"), dict) else {}
    warnings = lg.read(graph, layout)
    if layout.get(lg.GROUPS_KEY) is not None and graph.layout_groups is None:
        raise LayoutGroupsRefused(
            "layout_group_refused", "; ".join(warnings) or
            "the layout groups of this graph have a shape this version does not know")
    before = {r["id"]: r for r in lg.groups(graph)}
    current = None
    try:
        for rec in frame_groups:
            current = rec["id"]
            # sciogliere un gruppo che non c'è più non è un errore: due persone
            # che lo sciolgono insieme vogliono la stessa cosa
            if rec.get("dissolve") is True and any(
                    r["id"] == current for r in lg.groups(graph)):
                em.dissolve_layout_group(graph, current)
        for rec in frame_groups:
            current = rec["id"]
            if rec.get("dissolve") is True:
                continue
            members = list(dict.fromkeys(rec.get("members") or []))
            now = {r["id"]: r for r in lg.groups(graph)}
            if current not in now:
                em.create_layout_group(graph, rec.get("name") or "", members,
                                       group_id=current, move=True)
            else:
                em.rename_layout_group(graph, current, rec.get("name") or "")
                old = now[current]["members"]
                gone = [m for m in old if m not in members]
                if gone:
                    em.remove_from_layout_group(graph, current, gone)
                came = [m for m in members if m not in old]
                if came:
                    em.add_to_layout_group(graph, current, came, move=True)
            # la descrizione la libreria la tiene e non la cambia: si scrive
            # nel record, che `groups()` poi rilegge con le sue regole
            raw = [dict(r) for r in graph.layout_groups or []]
            for r in raw:
                if r["id"] == current:
                    if isinstance(rec.get("description"), str) and rec["description"]:
                        r["description"] = rec["description"]
                    else:
                        r.pop("description", None)
            graph.layout_groups = raw
        for rec in frame_groups:
            current = rec["id"]
            if rec.get("dissolve") is True:
                continue
            em.set_layout_group_parent(graph, current, rec.get("parent") or None)
    except lg.LayoutGroupError as exc:
        raise LayoutGroupsRefused("layout_group_refused", str(exc), current) from exc
    after = lg.groups(graph)
    changed: List[Dict[str, Any]] = [r for r in after if before.get(r["id"]) != r]
    still = {r["id"] for r in after}
    changed += [{"id": gid, "dissolve": True} for gid in before if gid not in still]
    return after, changed


def _rect(raw: Any) -> Optional[Dict[str, float]]:
    """`{x, y, w, h}` numeri finiti, o None. Nient'altro entra nel layout."""
    if not isinstance(raw, dict):
        return None
    out: Dict[str, float] = {}
    for key in ("x", "y", "w", "h"):
        value = raw.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        if value != value or value in (float("inf"), float("-inf")):
            return None
        out[key] = value
    return out


def _empty_container(room_id: str, title: str = "") -> Dict[str, Any]:
    """A room nobody has ever written: an empty container-of-one.

    A container, not a bare graph, because that is what an em.json IS since the
    multigraph decision — a relay that invented a different starting shape would
    hand its first client a document the rest of the ecosystem does not read.

    Its graph is named after the room's TITLE: measured on 4 Oct 2026, the room
    «Templu Mare Q11» showed its graph in EMStudio as `templu-mare-q11`, because
    the seeding ops carry nodes and edges and never the graph's name.
    """
    return {
        "header": {"format": "em.json", "version": "1.0"},
        "graphs": {room_id: {"graph_id": room_id, "name": (title or room_id),
                             "nodes": [], "edges": []}},
        "active_graph_id": room_id,
    }
