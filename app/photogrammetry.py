"""The processing connector, exposed — HTTP around a decision made elsewhere.

Everything this module knows about photogrammetry it learned from
``s3dgraphy.photogrammetry``: which refusals apply, what a delta looks like, what
the two modes mean. What lives HERE is the three things only a server can do:

1. **stage** — turn the graph's record of a photo cluster into actual bytes, by
   reading each resource's digest out of the room's document and fetching it
   from this node's store;
2. **run it out of band** — a reconstruction is minutes, and an HTTP request
   that waits minutes is a request something between here and the client will
   drop. So the endpoint answers a job id and the work continues on a thread;
3. **land it** — publish the produced bytes into the store and apply the delta
   to the room, as ordinary CRDT operations, so what appears is exactly what
   would have appeared had a person drawn it.

**The declared limit of the job registry.** It is in memory. A restart forgets
that a job existed — and the run itself does NOT stop: it is on the engine, it
has a uuid, and the uuid is in the record and in the log. That is a worse answer
than a durable queue and a much better one than pretending: a job store in the
room's document would put scheduling noise into a scientific record, and a real
queue is a service this node does not have yet. Stated, not hidden.
"""

from __future__ import annotations

import hashlib
import json as _json
import logging
import os
import posixpath
import threading
import time
import uuid as _uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

log = logging.getLogger("stratigraph.photogrammetry")

#: where the engine is. Unset = this node has no engine, and the endpoint says
#: so with a 503 instead of timing out against nothing.
NODEODM_URL = (os.environ.get("NODEODM_URL") or "").strip()

# IL LAVORO E IL SUO REGISTRO stanno ora in `jobs.py`, perche' la proiezione
# mostra la stessa faccia (E.D., 22 dic 2026). I nomi restano esportati da qui:
# erano pubblici, e un confine nuovo non rompe un richiamo.
from .jobs import JOB_HISTORY, Job, JobRegistry  # noqa: E402,F401

#: Il tetto di una corsa, in secondi.
#:
#: Era un'ora, e un'ora bastava finché il motore girava con le impostazioni
#: usuali. Con quelle da scavo non basta più: 18 foto hanno preso 15 min 57 s
#: (misurato il 22 dic 2026 su Ilici, due processi). Sessanta foto non costano
#: tre volte tanto — il confronto fra immagini cresce più in fretta del loro
#: numero — e con un conto prudente stanno fra l'ora e mezza e le tre ore.
#: Questo è un conto, non una misura: finché nessuno fa girare sessanta foto
#: davvero, il numero qui sotto è largo apposta. Un lavoro ucciso al minuto
#: 61 è un pomeriggio di scavo buttato; un lavoro lasciato correre per quattro
#: ore su un nodo da campo è una ventola che gira, e si vede.
JOB_DEADLINE = float(os.environ.get("EM_PHOTOGRAMMETRY_DEADLINE", "14400"))


def configured() -> bool:
    return bool(NODEODM_URL)


def describe() -> str:
    return (f"nodeodm at {NODEODM_URL}" if NODEODM_URL
            else "no photogrammetric engine configured (NODEODM_URL unset)")


# ── the job ──────────────────────────────────────────────────────────────────

JOBS = JobRegistry()


# ── staging: the graph's record of a cluster becomes bytes ───────────────────

class StagingError(LookupError):
    """The cluster could not be turned into photographs. Says which one."""


def stage_cluster(document: Dict[str, Any], cluster_ref: str, *,
                  fetch: Callable[[str], Optional[bytes]],
                  limit: int = 500) -> Tuple[List[Tuple[str, bytes]], List[str], str]:
    """Read a cluster out of a room document and fetch its bytes.

    ``cluster_ref`` is either a ``crmdig:D12`` acquisition (then its members are
    the photographs) or a single resource id (then it is the only one). Both are
    accepted because both are true records — the field assistant's ingest makes
    an acquisition, and a hand-attached photograph does not.

    Returns ``(images, resource_ids, acquisition_id)``. The FILENAMES are the
    resources' names: a control file refers to photographs by name, so renaming
    them here would silently destroy the caller's control — the same refusal the
    engine client makes, honoured at the point the names are chosen.

    Every absence is named. A resource whose bytes are not in this node's store
    is a :class:`StagingError` and not a silently shorter cluster: a
    reconstruction from 8 of the 10 photographs somebody sent is a different
    reconstruction, and nobody asked for it.
    """
    nodes, edges = _live(document)
    node_by_id = {n.get("id"): n for n in nodes if n.get("id")}
    target = node_by_id.get(cluster_ref)
    if target is None:
        raise StagingError(f"no node '{cluster_ref}' in this room")

    kind = str(target.get("node_type") or target.get("type") or "")
    acquisition_id = ""
    if kind in ("dtc_acquisition", "dtc_process"):
        acquisition_id = cluster_ref
        members = [e.get("target") for e in edges
                   if e.get("source") == cluster_ref
                   and e.get("edge_type") == "dtc_had_output"]
    elif kind == "resource":
        members = [cluster_ref]
    else:
        # a stratigraphic unit: the photographs hanging off it
        members = [e.get("target") for e in edges
                   if e.get("source") == cluster_ref
                   and e.get("edge_type") == "has_linked_resource"]
        if not members:
            raise StagingError(
                f"'{cluster_ref}' is a {kind or 'node'} with no linked "
                f"resources: name an acquisition, a resource, or a unit that "
                f"has photographs on it")

    images: List[Tuple[str, bytes]] = []
    resource_ids: List[str] = []
    missing: List[str] = []
    for ref in members:
        node = node_by_id.get(ref)
        if node is None or str(node.get("node_type") or node.get("type")) != "resource":
            continue
        data = node.get("data") or {}
        media = str(data.get("media_type") or "")
        if media and not media.startswith("image/"):
            continue                       # a cluster is photographs, not the PDF beside them
        digest = str(data.get("checksum") or "")
        if not digest:
            missing.append(f"{ref} (no checksum recorded)")
            continue
        blob = fetch(digest)
        if blob is None:
            missing.append(f"{ref} ({digest})")
            continue
        images.append((_filename(node, ref, len(images)), blob))
        resource_ids.append(str(ref))
        if len(images) >= limit:
            break

    if missing:
        raise StagingError(
            f"{len(missing)} photograph(s) of '{cluster_ref}' are not in this "
            f"node's store: " + ", ".join(missing[:4])
            + ("…" if len(missing) > 4 else "")
            + ". A reconstruction from a subset is a different reconstruction.")
    if not images:
        raise StagingError(
            f"'{cluster_ref}' names no photographs this node holds")
    return images, resource_ids, acquisition_id


def _filename(node: Dict[str, Any], ref: str, index: int) -> str:
    raw = str((node.get("data") or {}).get("filename")
              or node.get("name") or ref).strip()
    if "." not in raw.rsplit("/", 1)[-1]:
        raw = f"{raw}.jpg"
    # a name with a slash in it would become a path inside the engine's upload
    return raw.replace("/", "_").replace("\\", "_") or f"image_{index:04d}.jpg"


def _live(document: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Every live node and edge of every graph in the container.

    Through s3Dgraphy's reader, so a tombstoned photograph is not staged: a
    resource somebody deleted must not come back inside a model.
    """
    from s3dgraphy.crdt import live_edges, live_nodes

    nodes: List[Dict[str, Any]] = []
    edges: List[Dict[str, Any]] = []
    for section in (document.get("graphs") or {}).values():
        if not isinstance(section, dict):
            continue
        try:
            nodes.extend(live_nodes(section))
            edges.extend(live_edges(section))
        except Exception:                    # a member that is not a graph
            continue
    return nodes, edges


# ── running it ───────────────────────────────────────────────────────────────

# ── gli stati della collocazione (MICRO del 26 dic 2026, s3Dgraphy dev235) ────
#
# Una collocazione ha quattro componenti — scala, orizzontamento, orientamento,
# posizione — e ognuna dice da dove viene. Che cosa sa QUESTO motore lo sa il
# server, non la libreria: ODM senza punti di controllo non ha niente da cui
# prendere nessuna delle quattro (la scala di Ilici valeva due metri per unità,
# misurato su due paline), quindi le dichiara tutte `arbitrary`. Con i punti di
# controllo tutte e quattro vengono da lì: `control`. Prima di oggi il modo
# locale non dichiarava niente, e «non dichiarato» si legge «non so» — vero, ma
# meno di quanto sappiamo.

def placement_origins(mode: str) -> Dict[str, str]:
    """Le origini che una ricostruzione di ODM dichiara, nel suo modo."""
    from s3dgraphy.photogrammetry.delta import PLACEMENT_COMPONENTS

    origin = "control" if mode == "absolute" else "arbitrary"
    return {component: origin for component in PLACEMENT_COMPONENTS}


def placement_words() -> Tuple[Tuple[str, ...], Tuple[str, ...], Tuple[str, ...]]:
    """Componenti, origini e sensori, PRESI DA s3Dgraphy e non riscritti qui.

    I termini sono del modulo SKOS em-placement, e la libreria li dichiara:
    copiarli in questo file vorrebbe dire avere due elenchi che un giorno
    diranno cose diverse. La porta li legge per costruire il suo rifiuto.
    """
    from s3dgraphy.nodes.georeferencing_node import RegistrationTransformNode as R
    from s3dgraphy.photogrammetry.delta import PLACEMENT_COMPONENTS

    return (tuple(PLACEMENT_COMPONENTS), tuple(R.ORIGINS), tuple(R.PRIOR_SENSORS))


def placement_declared(mode: str, placement: Optional[Dict[str, Any]] = None
                       ) -> Dict[str, Any]:
    """Le quattro componenti finali: quelle del motore, e quelle di chi chiama.

    IL CHIAMANTE SA COSE CHE IL MOTORE NON SA (E.D., 25 dic 2026). Il modo dice
    ciò che il motore ha risolto: senza punti di controllo ODM non misura nulla,
    e le quattro sono `arbitrary`. Ma una distanza presa con la rotella, il GPS
    delle foto, la gravità dell'IMU e la bussola sono misure vere, fatte da
    qualcuno, e il nodo le scrive come `prior` col sensore che le ha prodotte.

    Il confine è uno: **ciò che il motore risolve dai punti di controllo resta
    `control`**. Una collocazione ha una scala sola, e fra la misura del motore
    e la parola di chi chiama vince la misura — detta, però, non taciuta: la
    componente messa da parte finisce negli avvisi del lavoro.
    """
    base = placement_origins(mode)
    origins = dict(base)
    sensors: Dict[str, str] = {}
    set_aside: List[str] = []
    for component, said in (placement or {}).items():
        if not isinstance(said, dict):
            continue
        origin = str(said.get("origin") or "").strip()
        sensor = str(said.get("sensor") or "").strip()
        if not origin:
            continue
        if base.get(component) == "control":
            # il motore l'ha misurata: la parola di chi chiama è messa da parte
            set_aside.append(component)
            continue
        origins[component] = origin
        if sensor:
            sensors[component] = sensor
    return {"origins": origins, "sensors": sensors, "set_aside": set_aside}


def placement_notes(set_aside: List[str]) -> List[str]:
    """Gli avvisi delle componenti messe da parte — una frase per componente."""
    return [f"{component}: the control points resolve it, so it stays "
            f"`control` and what the caller declared was set aside"
            for component in set_aside]


def subjects_of(subject: Any) -> List[str]:
    """`subject` come elenco: una stringa, una lista, o niente.

    Una serie per più US produce UN modello legato a tutte (E.D., 23 dic 2026).
    L'ordine resta quello di chi chiama, i doppioni cadono.
    """
    if subject is None:
        return []
    raw = [subject] if isinstance(subject, str) else list(subject)
    out: List[str] = []
    for item in raw:
        text = str(item or "").strip()
        if text and text not in out:
            out.append(text)
    return out


def _check_subjects(document: Dict[str, Any], subjects: List[str]
                    ) -> Tuple[List[str], List[str]]:
    """Le unità della serie che ci sono, e quelle nominate che non ci sono.

    IL MODELLO DELLA SERIE (E.D., 23 dic 2026). Un arco verso un nodo che non
    c'è è una frase senza soggetto: misurato sulla stanza `podere-sette-2026`,
    `US42 → model` e `US25 → foto` puntavano a unità mai create. Due strade
    sole, «mai inventare, e mai tacere»: o l'unità si crea quando la stanza lo
    consente, o il lavoro lo dice. Qui la stanza NON lo consente — il numero di
    un'unità lo dà una persona, e il nodo non assegna numeri in silenzio
    (regola del 12 novembre, `numbers.py`) — quindi il lavoro va avanti, non
    scrive l'arco, e nomina l'unità mancante negli avvisi. Fino al 24 dicembre
    era un 404 prima del lavoro: la serie su una US non ancora creata non si
    poteva ricostruire affatto, e il modello era perso per un nome.
    """
    if not subjects:
        return [], []
    nodes, _edges = _live(document)
    present = {str(n.get("id")) for n in nodes if n.get("id")}
    return ([s for s in subjects if s in present],
            [s for s in subjects if s not in present])


# ── la data d'acquisizione (MICRO «il modello della serie», 23 dic 2026) ─────
#
# «Quando è stato scattato» e «quando il nodo ha ricevuto il file» si somigliano
# troppo per lasciarle indistinte. In ordine di fiducia: l'istante che il campo
# ha già scritto (StratiField legge `DateTimeOriginal` e lo mette sull'evento di
# scatto, `data.taken_at` di un `dtc_acquisition` che ha la foto fra le uscite),
# poi l'EXIF letto dai byte (Pillow è nell'immagine dal 23 dic), poi la data
# della serie. Il lavoro dice quale ha usato.

_EXIF_TAG = 36867            # DateTimeOriginal
_EXIF_OFFSET = 36881         # OffsetTimeOriginal
_EXIF_IFD = 0x8769


def _exif_iso(raw: Any, offset: Any = None) -> Optional[str]:
    """`2026:12:23 13:40:02` → `2026-12-23T13:40:02` (+ offset, se c'è). Una
    data storta (`0000:…`) è nessuna data; senza offset nessun fuso inventato."""
    import re
    found = re.fullmatch(r"(\d{4}):(\d{2}):(\d{2})[ T](\d{2}):(\d{2}):(\d{2})",
                         str(raw or "").strip())
    if not found or found.group(1) == "0000" or found.group(2) == "00":
        return None
    y, mo, d, h, mi, se = found.groups()
    off = str(offset or "").strip()
    return f"{y}-{mo}-{d}T{h}:{mi}:{se}" + (off if re.fullmatch(r"[+-]\d{2}:\d{2}", off) else "")


def _exif_of_bytes(blob: bytes) -> Optional[str]:
    try:
        import io

        from PIL import Image
        with Image.open(io.BytesIO(blob)) as img:
            exif = img.getexif()
            ifd = exif.get_ifd(_EXIF_IFD) if hasattr(exif, "get_ifd") else {}
            return _exif_iso(ifd.get(_EXIF_TAG) or exif.get(_EXIF_TAG),
                             ifd.get(_EXIF_OFFSET))
    except Exception:                    # no Pillow, not an image, no EXIF
        return None


def acquisition_date(document: Dict[str, Any], resource_ids: List[str],
                     images: List[Tuple[str, bytes]], acquisition_id: str
                     ) -> Tuple[Optional[Dict[str, str]], Optional[str]]:
    """``({start, end}, da dove)`` — da dove è ``field``, ``exif``,
    ``field+exif`` o ``series``; ``(None, None)`` se nessuna delle tre sa.

    Per ogni foto: l'istante del campo, altrimenti l'EXIF dei suoi byte. La
    campagna va dal primo all'ultimo scatto. Solo se nessuna foto sa niente,
    la data della serie (`created_at` del D12): è quando la serie è stata
    chiusa, non quando è stata scattata, e il lavoro lo dice.
    """
    nodes, edges = _live(document)
    by_id = {n.get("id"): n for n in nodes if n.get("id")}
    field_at: Dict[str, str] = {}
    for e in edges:
        if e.get("edge_type") != "dtc_had_output" or e.get("source") == acquisition_id:
            continue
        shot = by_id.get(e.get("source")) or {}
        if str(shot.get("node_type") or "") != "dtc_acquisition":
            continue
        taken = (shot.get("data") or {}).get("taken_at")
        if taken and e.get("target") in resource_ids:
            field_at[str(e.get("target"))] = str(taken)
    for ref in resource_ids:
        data = (by_id.get(ref) or {}).get("data") or {}
        exif = ((data.get("source_fields") or {}).get("exif") or {})
        if ref not in field_at:
            got = data.get("taken_at") or _exif_iso(exif.get("DateTimeOriginal"),
                                                     exif.get("OffsetTimeOriginal"))
            if got:
                field_at[ref] = str(got)
    instants: List[str] = []
    sources = set()
    for ref, (_name, blob) in zip(resource_ids, images):
        if ref in field_at:
            instants.append(field_at[ref])
            sources.add("field")
            continue
        got = _exif_of_bytes(blob)
        if got:
            instants.append(got)
            sources.add("exif")
    if instants:
        instants.sort()
        return ({"start": instants[0], "end": instants[-1]},
                "+".join(s for s in ("field", "exif") if s in sources))
    series = by_id.get(acquisition_id) or {}
    when = (series.get("data") or {}).get("created_at")
    if when:
        return {"start": str(when), "end": str(when)}, "series"
    return None, None


def _epoch_for(document: Dict[str, Any], acquired: Any) -> Any:
    """L'epoca che terrà l'RM di un modello collocato: quella della stanza che
    copre l'anno degli scatti, o una «Stato attuale» nuova (la regola è di
    s3Dgraphy, `present_state_epoch`). ``None`` se il documento non si legge."""
    try:
        from s3dgraphy.importer.emjson_importer import parse_emjson
        from s3dgraphy.photogrammetry import present_state_epoch
        graph, _w = parse_emjson(document)
        chosen = present_state_epoch(graph, acquired)
    except Exception as exc:                  # a room the reader cannot open
        log.warning("epoch for the model not chosen: %s", exc)
        return None
    return chosen["node"] or chosen["epoch_id"]


def _landing_available() -> bool:
    """La s3Dgraphy montata sa che cosa diventa il modello (dev237, MICRO «il
    modello della serie»)? Finché il pin del server non sale alla dev nuova su
    PyPI, un'immagine può montarne una di prima: allora si chiama la forma di
    prima, e il lavoro non fallisce per un argomento che la libreria non
    conosce."""
    try:
        from s3dgraphy.photogrammetry import promote_model_to_rm  # noqa: F401
    except ImportError:
        return False
    return True


NEW_LANDING = _landing_available()


def _accepted(fn: Callable[..., Any], kwargs: Dict[str, Any]) -> Dict[str, Any]:
    """Solo gli argomenti che `fn` accetta (una libreria di prima ne sa meno)."""
    import inspect
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return {}
    if any(p.kind is p.VAR_KEYWORD for p in params.values()):
        # api.build_photogrammetry_delta passa **kwargs: si chiede alla funzione vera
        try:
            from s3dgraphy.photogrammetry import build_photogrammetry_delta as real
            params = inspect.signature(real).parameters
        except Exception:
            return {}
    return {k: v for k, v in kwargs.items() if k in params}


def preflight(*, mode: str, gcps: Any, author: Optional[str],
              origins: Optional[Dict[str, str]] = None,
              sensors: Optional[Dict[str, str]] = None) -> None:
    """I rifiuti di s3Dgraphy, chiesti PRIMA di dare un numero di lavoro.

    Un modo sconosciuto, `absolute` senza punti, con meno di tre punti visti
    sulle foto (`solvable`), o senza CRS: la libreria li rifiutava già, ma solo
    a corsa finita — ore di motore per sentirsi dire che i marker non bastavano.
    La domanda è la stessa che si farà alla fine, con un modello finto: nessuna
    seconda regola scritta qui. Solleva `ValueError` con le parole della libreria.
    """
    import s3dgraphy.api as em

    trial = em.build_photogrammetry_delta(
        input_resources=["preflight"],
        output_model=em.produced_model("sha256:" + "0" * 64),
        gcp_set=gcps, author=author, mode=mode,
        origins=(origins or placement_origins(mode)
                 if mode in ("local", "absolute") else None),
        **(_accepted(em.build_photogrammetry_delta, {"sensors": sensors})
           if sensors else {}))
    if not trial.get("ok"):
        raise ValueError(trial.get("message") or "refused by s3Dgraphy")


def start(job: Job, *, document: Dict[str, Any], cluster_ref: str,
          subject_id: Any, gcps_payload: Optional[Dict[str, Any]],
          fetch: Callable[[str], Optional[bytes]],
          publish: Callable[[bytes, str], Dict[str, Any]],
          apply_delta: Callable[[Job, Dict[str, Any]], None],
          options: Optional[Dict[str, Any]] = None,
          placement: Optional[Dict[str, Any]] = None,
          engine_version: Optional[str] = None,
          client: Any = None) -> Job:
    """Stage, reconstruct, publish, apply — on a daemon thread.

    The refusals that can be made WITHOUT the engine are made here, on the
    request's own thread, so a caller that got a job id knows the job was at
    least possible. Everything after the first engine call is out of band.
    """
    import s3dgraphy.api as em

    from .nodeodm_client import DEFAULT_OPTIONS, ENGINE_NAME, NodeODMClient

    gcps = None
    if gcps_payload:
        # raises on a point that controls nothing — before a job id is handed out
        gcps = em.gcp_set(str(gcps_payload.get("id") or f"gcp.{job.job_id[:8]}"),
                          gcps_payload.get("points") or [],
                          crs=gcps_payload.get("crs"),
                          name=str(gcps_payload.get("name")
                                   or "Ground control points"))
    # le quattro componenti: quelle del motore, e quelle che dice chi chiama
    declared = placement_declared(job.mode, placement)
    # i marker, e il modo, verificati prima del 202 (raises ValueError)
    preflight(mode=job.mode, gcps=gcps, author=job.author,
              origins=declared["origins"], sensors=declared["sensors"])
    job.status = "staging"
    images, resource_ids, acquisition_id = stage_cluster(
        document, cluster_ref, fetch=fetch)
    job.image_count = len(images)
    series_node = next((n for n in _live(document)[0]
                        if n.get("id") == acquisition_id), {}) if acquisition_id else {}
    named = subjects_of(subject_id)
    if not named:
        # la serie dice da sé su quali unità è stata scattata (StratiField:
        # `data.subjects` del D12): senza un `subject` esplicito valgono quelle
        named = subjects_of((series_node.get("data") or {}).get("subjects"))
    subjects, missing_subjects = _check_subjects(document, named)
    acquired, acquired_from = acquisition_date(document, resource_ids, images,
                                               acquisition_id)
    # il documento della campagna porta il nome della serie
    campaign_name = str(series_node.get("name") or cluster_ref)
    engine = client or NodeODMClient(NODEODM_URL)

    gcp_list = gcps.gcp_list() if gcps is not None else None

    def _work() -> None:
        job.status = "running"
        notes: List[str] = [
            f"unit {u!r} is named by the series but is not in this room: no "
            f"edge was written to it (a unit's number is given by a person, "
            f"never by the node) — create it and link the campaign document"
            for u in missing_subjects]
        notes.extend(placement_notes(declared["set_aside"]))
        if acquired_from == "series":
            notes.append("no photograph says when it was taken: the campaign "
                         "carries the date the series was closed")
        elif acquired is None:
            notes.append("no date of acquisition could be read: the campaign "
                         "document carries none")
        # LA VERSIONE DEL MOTORE (22 dic 2026). `pg.start` l'accettava e
        # nessuno la passava, quindi nella provenienza restava vuota. Si chiede
        # al motore stesso, qui dentro e non nella rotta: chiedere a ODM come
        # si chiama è una cosa che sa questo modulo, e la porta REST non deve
        # imparare a parlargli.
        versione = engine_version or getattr(engine, "engine_version", lambda: None)()
        # ── the engine. THIS is the part that knows what NodeODM is ──────────
        try:
            task, archive = engine.run(
                images, options=options, gcp_list=gcp_list, name=cluster_ref,
                poll=5.0, deadline=JOB_DEADLINE,
                on_progress=lambda t: _progress(job, t))
        except Exception as exc:                     # the engine, or the network
            job.status, job.error = "failed", f"{type(exc).__name__}: {exc}"
            job.finished_at = time.time()
            log.warning("photogrammetry job %s failed: %s", job.job_id, exc)
            return
        job.task_uuid = task.uuid

        found = read_archive(archive, sent=[n for n, _ in images])
        notes.extend(found["warnings"])
        if found["model"] is None:
            job.status = "failed"
            job.error = (f"task {task.uuid} finished but the archive holds no "
                         f"model in a form we read "
                         f"({', '.join(MODEL_CANDIDATES)}): the run is on the "
                         f"node, nothing was written to the graph")
            job.finished_at = time.time()
            return

        # ── the bytes, published BEFORE the graph points at them ─────────────
        outputs: List[Dict[str, Any]] = []
        stored = _publish_one(publish, "model", found["model"], outputs)
        if found["point_cloud"] is not None:
            _publish_one(publish, "point_cloud", found["point_cloud"], outputs)
        # LA MESH NUDA E LE CAMERE (22 dic 2026): senza queste due una traccia
        # disegnata su una foto non si può riportare sul modello, ed erano
        # esattamente le due cose che l'archivio non conteneva.
        if found["mesh"] is not None:
            _publish_one(publish, "mesh", found["mesh"], outputs)
        if found["cameras"] is not None:
            # l'originale del motore, sempre: è il dato, e nessun formato
            # comune lo sostituisce
            _publish_one(publish, "cameras", found["cameras"], outputs)
            comune = cameras_common(found["cameras"][1])
            if comune is not None:
                _publish_one(publish, "cameras",
                             ("cameras.em-camera-set.json",
                              _json.dumps(comune, ensure_ascii=False).encode("utf-8")),
                             outputs)
            else:
                notes.append(
                    "camera poses deposited in the engine's own format only: "
                    "the common «em-camera-set» form needs em-mask-projection, "
                    "which is not installed here")
        # the whole archive too: a run you cannot re-open is a run nobody can check
        _publish_one(publish, "archive", ("all.zip", archive), outputs)

        # ── the MEANING, which is s3Dgraphy's and not ours ───────────────────
        rms = rms_from_report(found.get("report"))
        if gcps is not None and rms is None:
            notes.append("registered, but the RMS of the fit could not be read")
        transform = None
        if rms is not None:
            # only when we actually measured something: the builder's own
            # canonical transform is the honest one otherwise
            transform = em.registration_transform(
                crs=gcps.crs if gcps is not None else None, rms=rms,
                name=("Registration (absolute)" if gcps is not None
                      else "Registration (site frame)"))
        landing = dict(
            # IL MODELLO DELLA SERIE (23 dic 2026, regola delle 20:15; le
            # quattro componenti del 24): la libreria decide che cosa diventa
            # — collocato, un RM della sua epoca; non collocato, un file del
            # documento della campagna, senza RM e senza trasformazione. Le
            # passiamo le unità che ci sono, la data degli scatti, il nome
            # della serie e l'epoca che terrebbe l'RM (usata solo se il
            # modello è collocato: un'epoca vuota sarebbe arredamento).
            subjects=subjects,
            acquired=acquired,
            document_name=campaign_name,
            epoch=_epoch_for(document, acquired) if NEW_LANDING else None,
            # mesh nuda, nuvola, camere, archivio: sull'atto, non nodi — e
            # dal 23 dic anche raggiungibili dal documento (model_products)
            products=[{"role": o["role"], "checksum": o["sha256"],
                       "url": o.get("url"), "media_type": o.get("media_type"),
                       "residency": o.get("residency") or "resident",
                       "name": o.get("filename")}
                      for o in outputs if o.get("role") != "model"])
        if not NEW_LANDING:
            # una s3Dgraphy di prima (il pin resta dov'è finché la dev nuova
            # non è su PyPI): la forma vecchia, un soggetto e gli altri sotto
            landing = {"subject": subjects[0] if subjects else None,
                       **_accepted(em.build_photogrammetry_delta,
                                   {"products": landing["products"]})}
        run = em.build_photogrammetry_delta(
            input_resources=resource_ids,
            output_model=em.produced_model(
                stored["sha256"], url=stored.get("url"),
                media_type=stored.get("media_type"),
                residency=stored.get("residency") or "resident",
                name=f"{cluster_ref} · {ENGINE_NAME} model"),
            transform=transform, gcp_set=gcps,
            author=job.author, mode=job.mode,
            acquisition=acquisition_id or None,
            origins=declared["origins"],
            # il sensore è un dettaglio facoltativo: una libreria che non lo
            # conosce ancora riceve le sole origini invece di un TypeError
            **_accepted(em.build_photogrammetry_delta,
                        {"sensors": declared["sensors"]}
                        if declared["sensors"] else {}),
            tool={"name": ENGINE_NAME, "version": versione,
                  "task_uuid": task.uuid,
                  "options": {**DEFAULT_OPTIONS, **(options or {})}},
            # QUANTE NE HA USATE DAVVERO, non quante gliene abbiamo date: su
            # Ilici il modello ne ha prese 9 di 19 e ha chiuso «completed».
            image_count=(found.get("images_used") or len(images)),
            at=_now(), warnings=notes, **landing)

        if not run.get("ok"):
            # the semantic refusal, surfaced with the library's own words
            job.status, job.error = "failed", run.get("message")
            job.finished_at = time.time()
            return
        if not NEW_LANDING:
            # LE ALTRE US, nella forma di prima (23 dic 2026): un arco per
            # ciascuna, con la stessa forma di id, così un tentativo converge
            model_id = run.get("model_id")
            delta_edges = (run.get("delta") or {}).setdefault("edges", [])
            for extra in subjects[1:]:
                delta_edges.append({
                    "id": f"{extra}__has_linked_resource__{model_id}",
                    "source": extra, "target": model_id,
                    "edge_type": "has_linked_resource"})
        job.detail = run.get("message") or ""
        job.result = {k: run.get(k) for k in
                      ("model_id", "transform_id", "gcp_set_id", "process_id")}
        job.result["outputs"] = outputs
        job.result["warnings"] = run.get("warnings") or []
        job.result["images_sent"] = found.get("images_sent")
        job.result["images_used"] = found.get("images_used")
        job.result["left_out"] = found.get("left_out") or []
        # LA SCALA, DETTA (22 dic 2026). Senza punti di controllo ODM dà una
        # scala arbitraria — a Ilici un'unità valeva circa due metri, misurato
        # su due paline. Chi apre quel modello legge metri e sbaglia, a meno
        # che il lavoro non dica che metri non sono.
        # …e dal 25 dicembre anche una scala dichiarata dal chiamante conta:
        # una distanza misurata o una scansione LiDAR sono misure vere.
        from s3dgraphy.nodes.georeferencing_node import (
            RegistrationTransformNode as _R)
        job.result["metric"] = (
            declared["origins"].get("scale") in _R.MEASURED_ORIGINS)
        # …e le quattro componenti, come le dice il grafo
        job.result["placement"] = declared["origins"]
        job.result["sensors"] = declared["sensors"]
        job.result["subjects"] = subjects
        # che cosa è diventato il modello, e su che cosa poggia la sua data
        for key in ("landing", "placed", "document_id", "rm_id", "epoch_id"):
            job.result[key] = run.get(key)
        job.result["acquired"] = acquired
        job.result["acquired_from"] = acquired_from
        job.result["missing_subjects"] = missing_subjects
        try:
            # AFTER the result is on the job: the applier adds to it, and an
            # assignment afterwards would drop what it wrote (measured).
            apply_delta(job, run)
        except Exception as exc:
            # the bytes ARE in the store and the run IS on the engine: say which
            # half landed rather than reporting a clean failure
            job.status = "failed"
            job.error = (f"the model was produced and stored but the graph was "
                         f"not written: {type(exc).__name__}: {exc}")
            job.finished_at = time.time()
            return
        job.progress = 100.0
        job.status = "done"
        job.finished_at = time.time()

    threading.Thread(target=_work, name=f"photogrammetry-{job.job_id[:8]}",
                     daemon=True).start()
    return job


# ── the archive: where THIS engine puts what ─────────────────────────────────
#
# Engine-specific by nature, which is exactly why it is here and not in the
# semantic library: these paths are NodeODM's layout, and a second engine has its
# own. Everything is optional and every absence is REPORTED — a version that moves
# a file must not make this return a model of zero bytes.

#: Ordered: the first match wins, and the order is the preference — glTF is what
#: the ecosystem consumes (design §1.5).
# ── l'archivio: QUELLO che sa di ODM sta altrove (22 dic 2026) ───────────────
#
# E.D.: ODM e la proiezione in moduli propri, dietro un'interfaccia neutra —
# lancia, stato, risultati — così che un domani possano uscire in un servizio a
# parte senza cambiare le porte REST. Questo file è la faccia; `odm_archive.py`
# è la sola parte che un altro motore renderebbe falsa, e `nodeodm_client.py` è
# il protocollo.
#
# I nomi restano esportati da qui perché erano già pubblici e qualcuno li
# importa: un confine nuovo non è una buona ragione per rompere un richiamo.
from .odm_archive import (  # noqa: E402  (dopo la docstring, come il resto)
    CAMERAS_CANDIDATES, MEDIA_TYPES, MESH_CANDIDATES, MODEL_CANDIDATES,
    OUTPUTS, POINTCLOUD_CANDIDATES, REPORT_CANDIDATES, cameras_common,
    read_archive, rms_from_report,
)


def _publish_one(publish: Callable[[bytes, str], Dict[str, Any]], role: str,
                 item: Tuple[str, bytes],
                 outputs: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Bytes into the store, and the record of where they went.

    The store speaks `ref`; the semantic layer speaks `sha256` and means the FULL
    reference (the thing a client verifies against). Translated once, here.
    """
    filename, blob = item
    media_type = MEDIA_TYPES.get(posixpath.splitext(filename)[1].lower(),
                                 "application/octet-stream")
    stored = publish(blob, media_type) or {}
    ref = stored.get("ref") or stored.get("sha256") or (
        "sha256:" + hashlib.sha256(blob).hexdigest())
    record = {"sha256": ref, "url": f"asset/{ref}", "media_type": media_type,
              "residency": "resident", "created": stored.get("created")}
    outputs.append({"role": role, "filename": filename, "bytes": len(blob),
                    **{k: v for k, v in record.items()
                       if k in ("sha256", "url", "media_type", "created",
                                "residency")}})
    return record


# ── the connector, DECLARED ──────────────────────────────────────────────────
#
# The descriptor moved here with the driver it names. s3Dgraphy keeps the generic
# contract (`contract/`) and the vocabulary; naming an engine is a fact about THIS
# node, and a node that runs COLMAP instead declares a different one.
#
# No new capability was invented: the set in `contract.connector` is closed on
# purpose, and this connector needs three that already exist — it reads the graph
# to find the cluster, writes the provenance, and attaches the bytes it produced.

def photogrammetry_descriptor(handler=None, *, version: Optional[str] = None):
    """The connector, as a promise. Declaring it buys the core's four refusals —
    and the one that matters for a machine act is the third: a write with no
    author is refused."""
    from s3dgraphy.contract.connector import ConnectorDescriptor
    from s3dgraphy.contract.core import Slot

    from .nodeodm_client import ENGINE_NAME

    return ConnectorDescriptor(
        name="photogrammetry",
        intents=["photogrammetry", "build-model", "reconstruct",
                 "costruisci il modello"],
        input_schema=[
            Slot("cluster", "string", True,
                 "the acquisition (or the resources) the photographs arrived as"),
            Slot("subject", "string", False,
                 "what is being reconstructed — a stratigraphic unit, or a "
                 "list of them: one model, linked to each"),
            Slot("mode", "string", False,
                 "'local' (scaled, site frame) or 'absolute' (registered by GCPs)"),
            Slot("gcps", "object", False,
                 "the control set: points, observations, CRS"),
        ],
        output="graph-delta",
        handler=handler,
        description=(f"A cluster of photographs becomes a placed 3D model: "
                     f"{ENGINE_NAME} reconstructs it, the graph records the "
                     f"genesis (crmdig:D7), the placement and, when there are "
                     f"ground control points, the evidence it was registered from."),
        service="rest",
        writes=True,
        host="app-side",
        transport=["direct", "lan"],
        capabilities=["read-graph", "write-graph", "attach-asset"],
        provenance="derivation",
        vendor={"engine": ENGINE_NAME, "engine_version": version},
    )


def _progress(job: Job, task: Any) -> None:
    job.task_uuid = getattr(task, "uuid", None) or job.task_uuid
    job.progress = float(getattr(task, "progress", 0.0) or 0.0)
    job.detail = getattr(task, "status_name", "") or job.detail


def _now() -> str:
    from s3dgraphy.editorial import now_iso
    return now_iso()


def delta_to_ops(delta: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The delta as the CRDT operations the room already speaks.

    Not a second write path: these are the same ``add_node`` / ``add_edge``
    operations EMStudio and the field assistant send, so a model that appears
    this way is indistinguishable from one somebody drew — including for the
    merge, the tombstones and the field clocks.
    """
    ops: List[Dict[str, Any]] = []
    nodes = list(delta.get("nodes") or [])
    process = delta.get("process")
    if process:
        nodes.append(process)
    for node in nodes:
        ops.append({"op": "add_node", "id": node["id"], "node": node})
    for edge in delta.get("edges") or []:
        ops.append({"op": "add_edge", "id": edge.get("id"),
                    "source": edge["source"], "target": edge["target"],
                    "edge_type": edge.get("edge_type")})
    return ops
