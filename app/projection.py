"""LA PROIEZIONE — una traccia disegnata su una foto diventa una proposta in 3D.

════════════════════════════════════════════════════════════════════════════════
## LA STESSA FACCIA DELLA FOTOGRAMMETRIA

E.D., 22 dicembre 2026: ODM e la proiezione dietro un'interfaccia neutra —
lancia, stato, risultati — «così che un domani possa uscire in un servizio a
parte senza cambiare le porte REST». Perciò questo modulo mostra gli stessi tre
verbi di `photogrammetry.py` e restituisce lo stesso oggetto «lavoro»
(`jobs.Job`): `main.py` non sa che esiste `em_mask_projection`, come già non sa
che esiste NodeODM.

## CHE COSA È IL RISULTATO

Una **proposta**, non un fatto. Una persona ha tracciato il contorno di una US
su una foto; il nodo lo porta sul modello e sulle altre foto. Chi era sul campo
controlla le maschere in StratiField, chi è in laboratorio guarda la regione in
EMStudio. Accettarla — e quindi creare l'estrattore — resta un gesto di
EMStudio, e per questo la proiezione **non aggiunge nodi alla stanza**: il
proposto diventa estrattore quando qualcuno lo accetta, e nel modello dei dati
manca ancora la forma per dire «questa regione è propagata da quella».

La provenienza viaggia perciò nel deposito, col profilo `em-bucket-dtc/1`:
software e versione, algoritmo, parametri, ingressi, chi ha lanciato, quando.

## IL CONTROLLO IN CAMPO, SENZA UNO STATO IN PIÙ

Tieni, scarta, correggi: per il nodo è una **nuova proiezione** con `revises`.
Le foto tenute o corrette entrano in `masks` (la correzione è un PNG nuovo);
quelle scartate restano fuori. Nessun registro di approvazioni da mantenere
allineato: la storia è la catena delle proiezioni.

Due regole che cambiano il risultato, e che vengono dalla libreria:

* **una maschera vuota è un voto contrario** — «guardo quel punto, e sta
  fuori». Una foto che nessuno ha guardato va lasciata fuori: tacere non è
  dire di no;
* le maschere disegnate dal modello sono una conseguenza della regione, e
  **votano soltanto dopo che una persona le ha tenute o corrette**.

## PERCHÉ UN PROCESSO A PARTE

Misurato: una mesh da 2,4 milioni di facce arriva a 1,3 GB con il motore
interno e tiene occupato Python. Un server che ospita stanze non può diventare
quel processo. Uno alla volta, per lo stesso motivo.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from .jobs import Job, JobRegistry

log = logging.getLogger("stratigraph.projection")

#: Il nome con cui questo nodo dichiara l'algoritmo, nella provenienza.
ENGINE_NAME = "em-mask-projection"

#: Il tetto di una proiezione, in secondi. Su Ilici (584 000 facce) una traccia
#: e una foto ridisegnata sono 0,6 s con Embree e 3,9 s senza; venti foto da
#: ridisegnare su una mesh grande stanno comodamente dentro, e oltre questo
#: tempo qualcosa non sta andando.
DEADLINE = float(os.environ.get("EM_PROJECTION_DEADLINE", "1800"))

#: Il lato lungo delle maschere ridisegnate dal modello. `draw` tira un raggio
#: per pixel, e senza Embree — che su ARM non c'è, né sul Mac né sul Raspberry
#: — una foto da 4320 × 2880 costa una cinquantina di secondi: diciotto ne
#: costano un quarto d'ora, misurato il 23 dic 2026 su Ilici. A 1600 il conto
#: scende di sedici volte e per un controllo in cantiere la maschera è la
#: stessa. Ogni maschera porta comunque scritta la sua misura e quella della
#: foto da cui viene. A zero si ridisegna a piena risoluzione.
MASK_MAX_SIDE = int(os.environ.get("EM_PROJECTION_MASK_MAX_SIDE", "1600") or 0)

#: UNO ALLA VOLTA. Non una coda: un rifiuto onesto, perché due proiezioni
#: insieme su un nodo da campo sono due processi che si contendono la memoria
#: e finiscono tutti e due male.
_SINGLE = threading.Lock()

JOBS = JobRegistry()


class PlanError(LookupError):
    """La richiesta non si può trasformare in un piano. Dice che cosa manca."""


def missing_library() -> Optional[str]:
    """La frase da dire quando la libreria non c'è, o `None` se c'è.

    `em-mask-projection` non è ancora pubblicata — E.D. rilegge prima README e
    licenza — e questo repository è pubblico, quindi non ne tiene copia. Un
    nodo senza libreria risponde 501 e lo dice, come già fanno `/v1/reproject`
    e `/v1/export-ttl`: una porta che tace è peggio di una porta chiusa.
    """
    try:
        import em_mask_projection                              # noqa: F401
    except Exception as exc:                                   # noqa: BLE001
        return (f"this node cannot project traces onto a model: the library "
                f"«em-mask-projection» is not installed here ({exc}). It is "
                f"mounted in the development stack and will be an extra "
                f"«[projection]» once published.")
    return None


def library_version() -> Optional[str]:
    try:
        from em_mask_projection import __version__
        return str(__version__)
    except Exception:                                          # noqa: BLE001
        return None


# ── leggere la stanza: le tracce, le foto, il modello ────────────────────────

def _live(document: Dict[str, Any]) -> Tuple[List[dict], List[dict]]:
    from .photogrammetry import _live as _live_pg
    return _live_pg(document)


def _resource_of(node: dict, edges: List[dict]) -> Optional[str]:
    """La foto su cui la traccia è stata disegnata.

    Due strade, perché il grafo ne scrive due: l'arco `is_on_resource` e la
    copia che il nodo tiene in `resource_id`. Si guardano tutt'e due, e la
    copia non vince sull'arco.
    """
    for edge in edges:
        if edge.get("source") == node.get("id") and edge.get("edge_type") == "is_on_resource":
            return str(edge.get("target"))
    data = node.get("data") or {}
    got = data.get("resource_id")
    return str(got) if got else None


def _polygon(node: dict) -> List[List[float]]:
    """Il contorno in frazioni del lato (0–1), comunque sia stato disegnato."""
    data = node.get("data") or {}
    kind = str(data.get("shape_kind") or "polygon")
    if kind == "rect":
        rect = [float(v) for v in (data.get("rect") or [])]
        if len(rect) != 4:
            raise PlanError(f"{node.get('id')}: a rect is [x, y, w, h] in [0,1]")
        x, y, w, h = rect
        return [[x, y], [x + w, y], [x + w, y + h], [x, y + h]]
    points = [[float(p[0]), float(p[1])] for p in (data.get("points") or [])]
    if len(points) < 3:
        raise PlanError(f"{node.get('id')}: a region2d polygon needs three points "
                        f"or more; this one has {len(points)}")
    return points


def plan_masks(document: Dict[str, Any], traces: List[str],
               masks: Optional[Dict[str, str]] = None,
               *, fetch: Callable[[str], Optional[bytes]],
               folder: str) -> Tuple[Dict[str, Any], List[str], Dict[str, str]]:
    """Da tracce e correzioni al dizionario «foto → maschera» del piano.

    Ritorna anche i nomi delle foto usate (per il referto) e la corrispondenza
    nome ↔ id della risorsa, che va conservata: le camere si riconoscono dal
    nome del file mandato al motore, e due foto con lo stesso nome nella stessa
    campagna si confonderebbero.
    """
    from .photogrammetry import _filename

    nodes, edges = _live(document)
    per_id = {n.get("id"): n for n in nodes if n.get("id")}
    piano: Dict[str, Any] = {}
    nomi: List[str] = []
    risorse: Dict[str, str] = {}

    def _foto(resource_id: str, chi: str) -> str:
        risorsa = per_id.get(resource_id)
        if risorsa is None:
            raise PlanError(f"{chi}: no resource '{resource_id}' in this room")
        nome = _filename(risorsa, resource_id, len(nomi))
        altro = risorse.get(nome)
        if altro and altro != resource_id:
            raise PlanError(
                f"two photographs in this room are both named {nome!r} "
                f"({altro} and {resource_id}): the cameras are recognised by "
                f"the file's name, so rename one of them first")
        risorse[nome] = resource_id
        if nome not in nomi:
            nomi.append(nome)
        return nome

    for trace_id in traces:
        nodo = per_id.get(trace_id)
        if nodo is None:
            raise PlanError(f"no node '{trace_id}' in this room")
        kind = str(nodo.get("node_type") or nodo.get("type") or "")
        if kind != "annotation_region":
            raise PlanError(f"'{trace_id}' is a {kind or 'node'}, not an annotation_region")
        data = nodo.get("data") or {}
        if str(data.get("geometry_kind") or "region2d") != "region2d":
            raise PlanError(f"'{trace_id}' is a {data.get('geometry_kind')} region: "
                            f"only region2d is drawn on a photograph")
        risorsa = _resource_of(nodo, edges)
        if not risorsa:
            raise PlanError(f"'{trace_id}' is not on any photograph "
                            f"(no is_on_resource edge, no resource_id)")
        nome = _foto(risorsa, trace_id)
        if nome in piano:
            raise PlanError(f"two traces on {nome!r}: join them into one region first")
        piano[nome] = {"polygon": _polygon(nodo), "from": "person", "trace": trace_id}

    for chiave, ref in (masks or {}).items():
        # la chiave è l'id della risorsa o il nome del file: tutt'e due capitano
        nome = _foto(chiave, "masks") if chiave in per_id else chiave
        blob = fetch(ref)
        if blob is None:
            raise PlanError(f"the mask for {nome!r} is not in this node's store ({ref})")
        percorso = os.path.join(folder, f"mask-{len(piano)}.png")
        with open(percorso, "wb") as fh:
            fh.write(blob)
        # UNA CORREZIONE VINCE SULLA TRACCIA: chi ha guardato la foto in campo
        # ha visto più cose di chi ha disegnato al buio.
        piano[nome] = {"png": percorso, "from": "person", "asset": ref}
        if nome not in nomi:
            nomi.append(nome)
    if not piano:
        raise PlanError("a projection needs at least one trace or one mask")
    return piano, nomi, risorse


# ── lanciare ─────────────────────────────────────────────────────────────────

def start(job: Job, *, mesh: bytes, cameras: bytes, document: Dict[str, Any],
          traces: List[str], masks: Optional[Dict[str, str]],
          params: Optional[Dict[str, Any]],
          publish: Callable[[bytes, str], Dict[str, Any]],
          fetch: Callable[[str], Optional[bytes]],
          unit: Optional[str] = None, revises: Optional[str] = None,
          deadline: float = DEADLINE) -> None:
    """Lancia la proiezione in un processo a parte. Non aspetta.

    La stessa firma morale di `photogrammetry.start`: prende il lavoro, lo
    porta avanti in un thread, e chi ha chiamato torna subito con un 202.
    """
    def _work() -> None:
        cartella = tempfile.mkdtemp(prefix="em-projection-")
        preso = _SINGLE.acquire(blocking=False)
        if not preso:
            job.status, job.error = "failed", (
                "another projection is running on this node: a projection is a "
                "process of its own and they do not share the memory well. "
                "Try again when it is done.")
            job.finished_at = time.time()
            shutil.rmtree(cartella, ignore_errors=True)
            return
        try:
            job.status, job.detail = "staging", "reading the room"
            maschere, nomi, risorse = plan_masks(
                document, traces, masks, fetch=fetch, folder=cartella)
            percorso_mesh = os.path.join(cartella, "model.ply")
            with open(percorso_mesh, "wb") as fh:
                fh.write(mesh)
            percorso_camere = os.path.join(cartella, "cameras.json")
            with open(percorso_camere, "wb") as fh:
                fh.write(cameras)

            piano = {"mesh": percorso_mesh, "cameras": percorso_camere,
                     "masks": maschere, "params": params or {},
                     "launched_by": job.author or "unknown",
                     "redraw_max_side": MASK_MAX_SIDE,
                     "out": cartella, "name": f"region-{job.job_id[:12]}"}
            job.status, job.detail = "running", f"{len(maschere)} photograph(s) vote"
            job.image_count = len(maschere)

            finito = subprocess.run(
                [sys.executable, "-m", "app.projection_worker"],
                input=json.dumps(piano).encode("utf-8"),
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                timeout=deadline, check=False,
                cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            if finito.returncode != 0:
                detto = (finito.stdout or b"").decode("utf-8", "replace").strip()
                perche = ""
                try:
                    perche = json.loads(detto).get("error") or ""
                except Exception:                              # noqa: BLE001
                    perche = (finito.stderr or b"").decode("utf-8", "replace")[-600:]
                job.status = "failed"
                job.error = perche or "the projection worker died without a word"
                job.finished_at = time.time()
                return
            reso = json.loads((finito.stdout or b"{}").decode("utf-8", "replace"))

            # ── il deposito ──────────────────────────────────────────────────
            uscite: List[Dict[str, Any]] = []
            for ruolo, percorso, tipo in (
                    ("region", reso.get("shape"), "application/x-ply"),
                    ("region_record", reso.get("record"), "application/json")):
                if percorso and os.path.exists(percorso):
                    with open(percorso, "rb") as fh:
                        blob = fh.read()
                    messo = publish(blob, tipo) or {}
                    uscite.append({"role": ruolo,
                                   "filename": os.path.basename(percorso),
                                   "bytes": len(blob),
                                   "sha256": messo.get("ref") or messo.get("sha256"),
                                   "media_type": tipo})
            maschere_fuori: List[Dict[str, Any]] = []
            for disegnata in reso.get("drawn") or []:
                percorso = disegnata.get("file")
                if not percorso or not os.path.exists(percorso):
                    maschere_fuori.append(disegnata)
                    continue
                with open(percorso, "rb") as fh:
                    blob = fh.read()
                messo = publish(blob, "image/png") or {}
                maschere_fuori.append({
                    "camera": disegnata.get("camera"), "image": disegnata.get("image"),
                    "from": "model", "pixels": disegnata.get("pixels"),
                    "size": disegnata.get("size"),
                    "of_size": disegnata.get("of_size"),
                    "reduced": bool(disegnata.get("reduced")),
                    "bytes": len(blob),
                    "sha256": messo.get("ref") or messo.get("sha256"),
                    "media_type": "image/png"})

            job.result = {
                "kind": "projection",
                "room_id": job.room_id,
                # IL NOME DELL'UNITÀ SI RIPORTA COM'È SCRITTO, e se manca si
                # dice che manca: inventarne uno qui sarebbe un'attribuzione.
                "unit": unit,
                "revises": revises,
                "region": reso.get("name"),
                "faces": reso.get("faces"),
                "area": reso.get("area"),
                # L'AREA NON È UN METRO QUADRO finché la scala non lo è. Il
                # record `em-region` scrive un numero e basta; qui si dice in
                # che cosa, perché un numero senza unità è un numero che
                # qualcuno un giorno cita. Con una ricostruzione in modo
                # `local` quelle unità sono arbitrarie: a Ilici una valeva
                # circa due metri.
                "area_units": "the model's own frame",
                "seconds": reso.get("seconds"),
                "outputs": uscite,
                "masks": maschere_fuori,
                "voted": reso.get("voted") or [],
                "photographs": nomi,
                "resources": risorse,
                "software": {"name": ENGINE_NAME, "version": library_version()},
                "params": params or {},
                "warnings": [],
            }
            if reso.get("without_camera"):
                job.result["warnings"].append(
                    "no camera for " + ", ".join(reso["without_camera"])
                    + ": those photographs are not part of the reconstruction, "
                      "so what they show could not be placed on the model")
            if any(m.get("reduced") for m in maschere_fuori):
                job.result["warnings"].append(
                    f"the masks drawn by the model are reduced to a long side "
                    f"of {MASK_MAX_SIDE} px, and each one carries the size of "
                    f"the photograph it comes from: enlarge before measuring "
                    f"on them")
            if not unit:
                job.result["warnings"].append(
                    "this projection says which photographs it used but not "
                    "which unit it is about: nobody wrote one, and the node "
                    "does not invent one")
            job.status = "done"
            job.detail = (f"{reso.get('faces')} faces, "
                          f"{len(maschere_fuori)} photograph(s) redrawn")
            # …e nell'indice, perche' una proposta che vive solo in questo
            # processo non e' una proposta: StratiField la cerchera' domani.
            job.finished_at = time.time()
            try:
                remember(job)
            except Exception as exc:                           # noqa: BLE001
                log.warning("l'indice delle proiezioni non ha accolto %s: %s",
                            job.job_id, exc)
                job.result.setdefault("warnings", []).append(
                    "this proposal was made but could not be written to the "
                    "node's index: it will not appear in the room's list after "
                    "a restart")
        except PlanError as exc:
            job.status, job.error = "failed", str(exc)
        except subprocess.TimeoutExpired:
            job.status, job.error = "failed", (
                f"the projection did not finish within {deadline:.0f} s and was "
                f"stopped; a mesh of millions of faces is slow without Embree")
        except Exception as exc:                               # noqa: BLE001
            log.exception("projection %s", job.job_id)
            job.status, job.error = "failed", f"{type(exc).__name__}: {exc}"
        finally:
            job.finished_at = time.time()
            _SINGLE.release()
            shutil.rmtree(cartella, ignore_errors=True)

    threading.Thread(target=_work, name=f"projection-{job.job_id[:8]}",
                     daemon=True).start()


# ── l'indice, perché una proposta deve sopravvivere a un riavvio ─────────────
#
# Il registro dei lavori sta in memoria, e va bene per un client che chiede
# «a che punto sei». Ma StratiField ed EMStudio chiedono un'altra cosa — «che
# proposte ci sono per la US 1337» — e la chiedono anche il giorno dopo, dopo
# che il nodo e' stato riavviato. Una risposta che dipende da un processo
# ancora acceso non e' una risposta.
#
# Lo stesso schema di `numbers.py`: memoria per le prove e un portatile,
# directory accanto alle ACL su un nodo vero. Non e' il grafo, perche' la
# proiezione non scrive nel grafo; e' il deposito che tiene il suo indice.

class InMemoryProjectionIndex:
    """Prove e portatile. Muore col processo, e lo dice."""

    def __init__(self) -> None:
        self._data: Dict[str, List[Dict[str, Any]]] = {}
        self._lock = threading.Lock()

    def add(self, room_id: str, record: Dict[str, Any]) -> None:
        with self._lock:
            self._data.setdefault(room_id, []).append(record)

    def list(self, room_id: str) -> List[Dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self._data.get(room_id, [])]


class DirectoryProjectionIndex:
    """Un `<stanza>.projections.json` per stanza, scritto per intero."""

    def __init__(self, root: str) -> None:
        import pathlib
        self.root = pathlib.Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def _path(self, room_id: str):
        safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in room_id)
        return self.root / f"{safe}.projections.json"

    def list(self, room_id: str) -> List[Dict[str, Any]]:
        path = self._path(room_id)
        if not path.is_file():
            return []
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:                                      # noqa: BLE001
            log.warning("indice delle proiezioni illeggibile: %s", path)
            return []

    def add(self, room_id: str, record: Dict[str, Any]) -> None:
        with self._lock:
            tutte = self.list(room_id)
            tutte.append(record)
            path = self._path(room_id)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(tutte, ensure_ascii=False, indent=1),
                           encoding="utf-8")
            tmp.replace(path)


def index_from_env(environ: Optional[Dict[str, str]] = None):
    env = environ if environ is not None else os.environ
    directory = (env.get("EM_PROJECTIONS_DIR") or env.get("EM_ACL_DIR")
                 or env.get("EM_SNAPSHOT_DIR"))
    return DirectoryProjectionIndex(directory) if directory else InMemoryProjectionIndex()


def describe(index) -> str:
    return {
        "InMemoryProjectionIndex": "memory (not durable — the proposals die with the process)",
        "DirectoryProjectionIndex": "directory (beside the ACLs)",
    }.get(type(index).__name__, type(index).__name__)


INDEX = index_from_env()


def remember(job: Job, index=None) -> None:
    """Scrive nell'indice la proposta appena fatta. Solo i fatti che servono a
    ritrovarla: il resto sta nel record depositato, che e' il documento."""
    (index or INDEX).add(job.room_id, {
        "job_id": job.job_id, "unit": job.result.get("unit"),
        "region": job.result.get("region"), "revises": job.result.get("revises"),
        "faces": job.result.get("faces"), "area": job.result.get("area"),
        "author": job.author, "at": job.finished_at,
        "outputs": job.result.get("outputs") or [],
        "masks": job.result.get("masks") or [],
        "photographs": job.result.get("photographs") or [],
        "software": job.result.get("software") or {},
    })


def proposals(room_id: str, unit: Optional[str] = None, index=None
              ) -> List[Dict[str, Any]]:
    """Le proposte di una stanza, le piu' recenti per prime.

    `unit` filtra per il nome dell'unita' COM'E' SCRITTO: nessuna normalizzazione,
    perche' «US 1337» e «us1337» sono due stringhe e decidere qui che sono la
    stessa cosa vorrebbe dire decidere al posto di chi scava.
    """
    tutte = (index or INDEX).list(room_id)
    if unit is not None:
        tutte = [r for r in tutte if r.get("unit") == unit]
    return sorted(tutte, key=lambda r: r.get("at") or 0, reverse=True)
