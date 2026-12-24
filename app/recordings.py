"""Le registrazioni di una stanza, e l'indirizzo a scadenza con cui si leggono.

Deciso nella riunione T7.3 del 15 dicembre 2026 con ARC, e prima ancora da E.D.
il 28 novembre: **StratiField mette l'audio nel bucket e passa ad ARC
l'indirizzo del dato; ARC non scrive nel bucket.** Questo chiude la decisione
aperta 1 del MCP2 — indirizzo a scadenza, non identità di servizio.

## Perché un indirizzo e non una chiave

Una *identità di servizio* (un client Keycloak di ARC con lettura sui bucket)
è una chiave che agisce a nome di nessuno: funziona anche quando non c'è
nessuno, e il registro non sa più dire QUALE PERSONA ha fatto leggere
quell'audio. L'indirizzo a scadenza parte sempre da un ORCID — chi lo chiede ha
un ruolo nella stanza —, dura pochi minuti, vale per un oggetto solo, e la
richiesta resta scritta. È il seguito naturale del biglietto d'ingresso di PT30:
un segreto che vale una volta, per una cosa sola, per poco.

## Due modi di firmare, un solo contratto per chi legge

Dove i byte stanno su un object store S3 (la dev stack con RustFS, un nodo
istituzionale) l'indirizzo è **firmato dallo store**: ARC lo apre e scarica
senza passare dal nodo, che è il punto — un'ora di registrazione non deve
attraversare il server per essere trascritta.

Dove i byte stanno su un volume (`EM_ASSET_DIR`, il nodo da campo) non c'è
niente da firmare: l'indirizzo è **del nodo**, `…/recordings/{ref}/bytes?pass=`,
con un lasciapassare opaco tenuto come i biglietti (impronta, oggetto, stanza,
scadenza). Per chi legge il contratto è identico: una URL che scade. Il
confine, perché si veda: `signed_by` dice `store` o `node`.

## Quello che questo modulo NON fa

**Non scrive nel DTC dell'oggetto.** Il prompt lo chiede, e la casa non lo
permette ancora: `corpus.append` esegue i quattro atti che la libreria
implementa (`resource`, `acquisition`, `derivation`, `attribution`) e nessuno
dei quattro dice «a questo oggetto è stato dato un indirizzo». Scriverlo
significherebbe un atto nuovo in s3Dgraphy, che questo giro ha fuori perimetro.
Quindi i rilasci stanno qui, nel registro del nodo, e si leggono accanto
all'elenco; spostarli nel DTC è una decisione aperta, scritta nel referto.
"""

from __future__ import annotations

import hashlib
import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

#: i due modi della voce (riunione T7.3, 15 dic 2026)
MODES = ("command", "diary")
#: come li scrive chi registra, nelle due lingue che il campo usa
MODE_WORDS = {"command": "command", "comando": "command",
              "diary": "diary", "diario": "diary"}

#: quanto dura un indirizzo se nessuno dice altro, e il tetto dichiarato
DEFAULT_SECONDS = 300
MAX_SECONDS = 3600


def _digest(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


@dataclass
class Release:
    """Un rilascio: chi, per quale oggetto, a quale motore, quando, fino a
    quando. Senza il lasciapassare: quello esiste una volta sola, in mano a chi
    l'ha chiesto."""

    ref: str
    room_id: str
    orcid: Optional[str]
    engine: str
    issued_at: float
    expires_at: float
    signed_by: str

    def as_dict(self) -> Dict[str, Any]:
        return {"ref": self.ref, "room": self.room_id, "by": self.orcid,
                "engine": self.engine, "signed_by": self.signed_by,
                "issued_at": _iso(self.issued_at),
                "expires_at": _iso(self.expires_at)}


def _iso(stamp: float) -> str:
    import datetime
    return (datetime.datetime.fromtimestamp(stamp, datetime.timezone.utc)
            .replace(microsecond=0).isoformat().replace("+00:00", "Z"))


@dataclass
class _Pass:
    digest: str
    ref: str
    room_id: str
    orcid: Optional[str]
    expires_at: float


class Addresses:
    """I lasciapassare vivi e il registro dei rilasci.

    In memoria: un riavvio li annulla tutti, ed è la cosa giusta per qualcosa
    che dura cinque minuti. Il registro dei rilasci è la memoria che resta — ed
    è l'unica cosa di cui qualcuno chiederà conto fra un mese.
    """

    def __init__(self) -> None:
        self._passes: Dict[str, _Pass] = {}
        self._released: List[Release] = []
        self._lock = threading.Lock()

    def issue(self, ref: str, room_id: str, orcid: Optional[str], *,
              engine: str = "", seconds: int = DEFAULT_SECONDS,
              signed_by: str = "node") -> Tuple[str, Release]:
        now = time.time()
        secret = "emr_" + secrets.token_urlsafe(32)
        release = Release(ref=ref, room_id=room_id, orcid=orcid,
                          engine=str(engine or ""), issued_at=now,
                          expires_at=now + int(seconds), signed_by=signed_by)
        with self._lock:
            self._sweep(now)
            self._passes[_digest(secret)] = _Pass(
                digest=_digest(secret), ref=ref, room_id=room_id, orcid=orcid,
                expires_at=release.expires_at)
            self._released.append(release)
        return secret, release

    def record(self, release: Release) -> None:
        """Un rilascio firmato dallo store: non c'è lasciapassare da tenere, ma
        il registro lo vuole lo stesso — è il registro che risponde a «chi ha
        fatto leggere quell'audio»."""
        with self._lock:
            self._released.append(release)

    def allows(self, secret: str, ref: str, room_id: str) -> bool:
        """Questo lasciapassare apre QUESTO oggetto in QUESTA stanza, adesso?"""
        raw = str(secret or "")
        if not raw.startswith("emr_"):
            return False
        with self._lock:
            found = self._passes.get(_digest(raw))
            if found is None or found.expires_at <= time.time():
                return False
            return found.ref == ref and found.room_id == room_id

    def released(self, ref: str = "", room_id: str = "") -> List[Dict[str, Any]]:
        with self._lock:
            rows = [r.as_dict() for r in self._released
                    if (not ref or r.ref == ref)
                    and (not room_id or r.room_id == room_id)]
        return rows

    def _sweep(self, now: float) -> None:
        for digest in [d for d, p in self._passes.items() if p.expires_at <= now]:
            self._passes.pop(digest, None)


ADDRESSES = Addresses()


def store_can_sign(store: Any) -> bool:
    """Lo store sa firmare un indirizzo da sé? Chiesto allo store e non al suo
    nome di classe: un backend nuovo che sappia farlo entra senza toccare qui."""
    return bool(getattr(store, "_client", None) and getattr(store, "bucket", None))


def signed_by_store(store: Any, ref: str, seconds: int) -> Optional[str]:
    """L'indirizzo firmato dall'object store, o None se non sa firmarlo.

    Una firma che non riesce NON diventa un errore del nodo: si torna None e
    chi chiama passa all'indirizzo del nodo. Un'ora di audio che passa dal
    server è lenta; un'ora di audio che non arriva è peggio.
    """
    if not store_can_sign(store):
        return None
    key = ref.split(":", 1)[1] if ":" in ref else ref
    try:
        return store._client.generate_presigned_url(   # noqa: SLF001 — è il suo client
            "get_object", Params={"Bucket": store.bucket, "Key": key},
            ExpiresIn=int(seconds))
    except Exception:  # noqa: BLE001 — qualunque cosa fallisca la firma
        return None


def mode_of(facts: Dict[str, Any]) -> str:
    """`command`, `diary` o `unknown`.

    Il modo lo dichiara chi registra, nella `technique` dell'atto — la stessa
    casella dove StratiField scrive già «dettatura». Il nodo non lo indovina:
    una registrazione senza modo dichiarato è `unknown`, e si vede.
    """
    said = str((facts or {}).get("technique") or "").strip().lower()
    return MODE_WORDS.get(said, "unknown")


# ── L'ELENCO DELLE REGISTRAZIONI DI UNA STANZA ───────────────────────────────
#
# Si legge dal DOCUMENTO DELLA STANZA, non dal registro del nodo, e la ragione
# è il ruolo: una stanza è esattamente l'insieme di cose che le persone di
# quella stanza possono vedere, e la porta ha già deciso chi entra. Leggere il
# corpus residente vorrebbe dire ricomporre a mano una visibilità che qui è
# già data.
#
# IL CONTRATTO CON CHI REGISTRA, scritto qui perché è l'unico posto dove può
# stare prima che StratiField lo riempia (il suo NIGHT è del 18 dicembre):
#
#   * la risorsa porta `data.checksum` — è così che il nodo la riconosce già;
#   * il MODO sta nella `technique` dell'atto di acquisizione, o in
#     `data.mode`: `command` o `diary` (anche in italiano). Senza, è `unknown`,
#     e si vede: il nodo non indovina;
#   * la DURATA, se dichiarata, è `data.duration_seconds`;
#   * una TRASCRIZIONE è una risorsa con `data.transcript_of` = il digest
#     dell'audio, `data.engine` = il motore che l'ha fatta, `data.version` = il
#     numero della versione. Una correzione è una versione nuova, mai una
#     riscrittura: lo chiede la decisione del 1° dicembre sulla voce come atto.

#: i tipi di nodo che valgono come «unità collegata» nell'elenco
_UNIT_KINDS = ("US", "USV", "USVs", "USVn", "USM", "SF", "USD", "serSU", "serUSV")


def _data(node: Any) -> Dict[str, Any]:
    value = node.get("data") if isinstance(node, dict) else None
    return value if isinstance(value, dict) else {}


def _audio(node: Dict[str, Any], held: Optional[Dict[str, Any]]) -> bool:
    data = _data(node)
    if str(data.get("mode") or "").strip().lower() in MODE_WORDS:
        return True
    if str(data.get("dtc_kind") or "") == "audio_recording":
        return True
    for where in (data.get("media_type"), (held or {}).get("media_type")):
        if str(where or "").lower().startswith("audio/"):
            return True
    return False


def list_for(document: Dict[str, Any], head: Any = None) -> List[Dict[str, Any]]:
    """Le registrazioni che questa stanza tiene, nell'ordine in cui le trova.

    `head(ref)` è lo store: chiesto per il tipo e la grandezza dei byte, perché
    è l'unico che li ha davvero visti. Uno store che non risponde non toglie la
    registrazione dall'elenco — toglie due campi, e si vede.
    """
    sections = document.get("graphs") if isinstance(document, dict) else None
    if not isinstance(sections, dict):
        sections = {}
    out: List[Dict[str, Any]] = []
    for graph_id, section in sections.items():
        if not isinstance(section, dict):
            continue
        # solo ciò che è in piedi: una registrazione ritirata, o l'arco che la
        # legava a un'unità e che qualcuno ha tolto, non si elenca (le lapidi
        # restano nel documento per la fusione, non per la vista)
        from s3dgraphy.crdt import live_edges, live_nodes
        nodes = [n for n in live_nodes(section) if isinstance(n, dict)]
        edges = [e for e in live_edges(section) if isinstance(e, dict)]
        by_id = {str(n.get("id") or n.get("node_id") or ""): n for n in nodes}
        # le trascrizioni, indicizzate per l'audio di cui parlano
        versions: Dict[str, List[Dict[str, Any]]] = {}
        for node in nodes:
            of = str(_data(node).get("transcript_of") or "").strip()
            if of:
                versions.setdefault(of.replace("sha256:", ""), []).append({
                    "id": str(node.get("id") or node.get("node_id") or ""),
                    "engine": str(_data(node).get("engine") or ""),
                    "version": _data(node).get("version"),
                    "checksum": str(_data(node).get("checksum") or "")})
        for node in nodes:
            digest = str(_data(node).get("checksum") or "").replace("sha256:", "")
            if not digest:
                continue
            ref = f"sha256:{digest}"
            held = None
            if head is not None:
                try:
                    held = head(ref)
                except Exception:  # noqa: BLE001 — uno store giù non è un elenco vuoto
                    held = None
            if not _audio(node, held):
                continue
            nid = str(node.get("id") or node.get("node_id") or "")
            linked = []
            for edge in edges:
                ends = (str(edge.get("source") or edge.get("edge_source") or ""),
                        str(edge.get("target") or edge.get("edge_target") or ""))
                if nid not in ends:
                    continue
                other = ends[0] if ends[1] == nid else ends[1]
                neighbour = by_id.get(other)
                if neighbour is None:
                    continue
                kind = str(neighbour.get("node_type") or "")
                if kind in _UNIT_KINDS:
                    linked.append({"id": other, "node_type": kind,
                                   "name": str(neighbour.get("name") or "")})
            data = _data(node)
            out.append({
                "ref": ref, "graph_id": str(graph_id),
                "name": str(node.get("name") or ""),
                "mode": (MODE_WORDS.get(str(data.get("mode") or "").strip().lower())
                         or mode_of({"technique": data.get("technique")})),
                "by": str(data.get("author") or data.get("recorded_by") or ""),
                "at": str(data.get("created") or data.get("recorded_at") or ""),
                "duration_seconds": data.get("duration_seconds"),
                "media_type": str((held or {}).get("media_type")
                                  or data.get("media_type") or ""),
                "size": (held or {}).get("size"),
                "held": held is not None,
                "units": linked,
                "transcripts": versions.get(digest, [])})
    return out
