"""QUELLO CHE SA DI ODM, E NIENT'ALTRO — l'archivio, i percorsi, le camere.

════════════════════════════════════════════════════════════════════════════════
## PERCHÉ UN MODULO SUO

E.D., 22 dicembre 2026: «tieni tutto ciò che è specifico di ODM e della
proiezione in moduli propri, dietro un'interfaccia neutra (lancia, stato,
risultati), così che un domani possa uscire in un servizio a parte senza
cambiare le porte REST.»

Qui dentro sta la sola conoscenza che un altro motore renderebbe falsa: in quale
cartella dell'archivio ODM mette il modello, come si chiama la mesh nuda, dove
finiscono le camere, che forma ha `reconstruction.json`. `photogrammetry.py`
resta la faccia — lancia, stato, risultati — e non nomina mai un percorso di
ODM; `nodeodm_client.py` resta il protocollo. Tre pezzi, tre mestieri: il
giorno in cui la fotogrammetria esce in un servizio a parte, le porte REST non
se ne accorgono.

════════════════════════════════════════════════════════════════════════════════
## LE DUE COSE MISURATE IL 22 DICEMBRE, SU `opendronemap/nodeodm:3.5.6`

**Le camere mancavano.** Senza GPS nelle foto, `all.zip` non contiene posizione
e orientamento delle camere: `cameras.json` porta solo gli obiettivi. Il dato
vive in `opensfm/reconstruction.json`, dentro il motore, che `--cleanup_tasks
_after` cancella. Il nodo conservava l'archivio e perdeva le camere — cioè
perdeva proprio ciò che serve a riportare una traccia 2D sul modello.
`POST /task/new` accetta `outputs`, un elenco che **sostituisce** quello usuale:
con `OUTPUTS` qui sotto tutto è arrivato.

**«Riuscito» con metà delle foto.** Con le impostazioni usuali ODM ha diviso 19
foto in tre gruppi staccati (9, 8, 2), ha ricostruito **il primo soltanto** e ha
chiuso con «completed». `reconstruction.json` è una lista: un elemento per
gruppo. Un lavoro che dichiara `done` su nove foto su diciannove non sta
mentendo — il modello c'è — ma lo dice solo se qualcuno conta, ed è ciò che
`images_used` e `left_out` servono a far dire.
"""

from __future__ import annotations

import io
import json
import logging
import posixpath
import zipfile
from typing import Any, Dict, List, Optional, Tuple

log = logging.getLogger("stratigraph.odm")

#: Ordinati: vince il primo che c'è, e l'ordine è la preferenza — glTF è ciò che
#: l'ecosistema consuma (design §1.5).
MODEL_CANDIDATES = (
    "odm_texturing/odm_textured_model_geo.glb",
    "odm_texturing/odm_textured_model.glb",
    "odm_texturing/odm_textured_model_geo.obj",
    "odm_texturing/odm_textured_model.obj",
)
POINTCLOUD_CANDIDATES = (
    "odm_georeferencing/odm_georeferenced_model.laz",
    "odm_georeferencing/odm_georeferenced_model.las",
    "odm_filterpoints/point_cloud.ply",
    "odm_georeferencing/odm_georeferenced_model.ply",
)
#: letto quando c'è, dichiarato quando manca — mai inventato
REPORT_CANDIDATES = (
    "odm_georeferencing/odm_georeferencing_model_geo.txt",
    "odm_report/stats.json",
)
#: LA MESH NUDA, e non il glb: il glb di ODM è compresso con Draco, la libreria
#: di proiezione non lo legge, e ha meno facce (480 033 contro 584 043 su
#: Ilici) — gli indici delle facce non corrisponderebbero. Misurato il 22 dic.
MESH_CANDIDATES = (
    "odm_meshing/odm_mesh.ply",
    "odm_meshing/odm_25dmesh.ply",
)
#: Dove stanno davvero posizione e orientamento delle camere.
CAMERAS_CANDIDATES = (
    "opensfm/reconstruction.json",
)

#: L'elenco che `POST /task/new` riceve in `outputs`, e che SOSTITUISCE quello
#: usuale: deve perciò coprire tutto ciò che questo nodo poi cerca
#: nell'archivio, o un file che prima arrivava smetterebbe di arrivare senza
#: che nessuno lo chieda.
OUTPUTS: Tuple[str, ...] = (
    "cameras.json",
    "images.json",
    "opensfm/reconstruction.json",
    "odm_meshing/odm_mesh.ply",
    "odm_texturing",
    "odm_georeferencing",
    "odm_filterpoints/point_cloud.ply",
    "odm_report",
    "all.zip",
)

MEDIA_TYPES = {".glb": "model/gltf-binary", ".gltf": "model/gltf+json",
               ".obj": "model/obj", ".laz": "application/vnd.laszip",
               ".las": "application/vnd.las", ".ply": "application/x-ply",
               ".zip": "application/zip", ".json": "application/json"}


def _first(archive: zipfile.ZipFile, names: set,
           candidates: Tuple[str, ...]) -> Optional[Tuple[str, bytes]]:
    for candidate in candidates:
        if candidate in names:
            return (posixpath.basename(candidate), archive.read(candidate))
    return None


def used_and_left_out(reconstruction: Optional[bytes],
                      sent: List[str]) -> Dict[str, Any]:
    """Quante foto sono entrate DAVVERO nel modello, e quali sono rimaste fuori.

    `reconstruction.json` è una lista di ricostruzioni, una per gruppo di foto
    che si sono riconosciute fra loro; ODM fa il modello del **primo** gruppo.
    Perciò «usate» sono le riprese di quel gruppo, e tutte le altre — comprese
    quelle di un secondo gruppo perfettamente ricostruito ma che nel modello
    non c'è — sono rimaste fuori. Dirlo al contrario sarebbe più gentile e
    falso.

    Un archivio senza quel file non fa fallire niente: si dichiara di non
    sapere, che è diverso da dichiarare che sono entrate tutte.
    """
    out: Dict[str, Any] = {"images_sent": len(sent), "images_used": None,
                           "left_out": [], "groups": []}
    if not reconstruction:
        return out
    try:
        gruppi = json.loads(reconstruction.decode("utf-8", "replace"))
    except Exception:                                  # noqa: BLE001
        log.warning("reconstruction.json illegibile: il conteggio delle foto resta ignoto")
        return out
    if not isinstance(gruppi, list) or not gruppi:
        return out
    riprese = [sorted((g.get("shots") or {}).keys()) if isinstance(g, dict) else []
               for g in gruppi]
    out["groups"] = [len(r) for r in riprese]
    usate = set(riprese[0])
    out["images_used"] = len(usate)
    out["left_out"] = [n for n in sent if n not in usate]
    return out


def read_archive(blob: bytes, *, sent: Optional[List[str]] = None) -> Dict[str, Any]:
    """Il modello, la nuvola, la mesh nuda, le camere e (se leggibile) i residui.

    Tutto è facoltativo e **ogni assenza è dichiarata**: una versione del motore
    che sposta un file non deve far restituire un modello di zero byte.
    """
    out: Dict[str, Any] = {"model": None, "point_cloud": None, "mesh": None,
                           "cameras": None, "report": None, "warnings": [],
                           "images_sent": len(sent or []), "images_used": None,
                           "left_out": [], "groups": []}
    try:
        archive = zipfile.ZipFile(io.BytesIO(blob))
    except zipfile.BadZipFile:
        out["warnings"].append("the engine's answer is not a zip archive")
        return out
    names = set(archive.namelist())

    out["model"] = _first(archive, names, MODEL_CANDIDATES)
    # QUANDO IL MODELLO NON È glTF, SI DICE (misurato il 23 dic 2026).
    #
    # L'ecosistema legge glTF (design §1.5), e i candidati sono in ordine di
    # preferenza proprio per questo. In una corsa con le impostazioni da scavo
    # il glb è stato scritto e poi è sparito: il registro del motore mostra
    # «Generating glTF Binary», la compressione Draco, e subito dopo «Packing
    # to single material», che riscrive la cartella della texture. Nell'archivio
    # è arrivato l'OBJ, con una texture da 112 MB. Il nodo ha fatto la cosa
    # giusta — un OBJ è un modello — ma in silenzio, e chi apre la stanza con un
    # visore glTF trova un file che non sa leggere.
    if out["model"] and not out["model"][0].lower().endswith((".glb", ".gltf")):
        out["warnings"].append(
            f"the model in this archive is {out['model'][0]} and not glTF, "
            f"which is what the ecosystem reads: the engine wrote a glb and a "
            f"later stage of its own run replaced the texturing folder. "
            f"Reconstructing with «texturing-single-material: false» is the "
            f"next thing to measure.")
    out["point_cloud"] = _first(archive, names, POINTCLOUD_CANDIDATES)
    if out["point_cloud"] is None:
        out["warnings"].append(
            "no point cloud in the archive: the model was published, the cloud "
            "was not (looked for " + ", ".join(POINTCLOUD_CANDIDATES) + ")")
    out["mesh"] = _first(archive, names, MESH_CANDIDATES)
    if out["mesh"] is None:
        out["warnings"].append(
            "no bare mesh in the archive: a trace can be projected onto the "
            "textured model only if a reader exists for it, and ODM's glb is "
            "Draco-compressed (looked for " + ", ".join(MESH_CANDIDATES) + ")")
    out["cameras"] = _first(archive, names, CAMERAS_CANDIDATES)
    if out["cameras"] is None:
        out["warnings"].append(
            "no camera poses in the archive: without them a 2D trace cannot be "
            "carried onto the model. Ask the engine for "
            "«opensfm/reconstruction.json» in the task's outputs.")

    report = None
    for candidate in REPORT_CANDIDATES:
        if candidate in names:
            try:
                report = archive.read(candidate).decode("utf-8", "replace")
            except OSError:                            # un membro troncato
                continue
            break
    out["report"] = report
    if report is None:
        out["warnings"].append(
            "no georeferencing report in the archive: the transform carries the "
            "CRS the caller stated and NO residuals — the fit's error is unknown, "
            "not zero")

    conteggio = used_and_left_out(out["cameras"][1] if out["cameras"] else None,
                                  list(sent or []))
    out.update(conteggio)
    if conteggio["left_out"]:
        nomi = ", ".join(conteggio["left_out"][:4])
        out["warnings"].append(
            f"The model uses {conteggio['images_used']} of "
            f"{conteggio['images_sent']} photographs; the others did not join "
            f"({nomi}{'…' if len(conteggio['left_out']) > 4 else ''}). "
            f"Photographs that overlap more may help.")
    return out


def rms_from_report(report: Optional[str]) -> Optional[float]:
    """L'unica forma che leggiamo: una riga che nomina un RMS e un numero.

    Volutamente stretta. Indovinare un formato attraverso le versioni di un
    motore è il modo in cui un numero che vuol dire altro finisce dentro un
    record che qualcuno cita.
    """
    if not report:
        return None
    for line in report.splitlines():
        if "rms" not in line.lower():
            continue
        for token in line.replace(",", " ").replace("=", " ").split():
            try:
                return float(token)
            except ValueError:
                continue
    return None


def cameras_common(reconstruction: bytes) -> Optional[Dict[str, Any]]:
    """Le camere nel formato comune `em-camera-set`, quando si può.

    La conversione la fa `em-mask-projection`, che non è ancora pubblicata:
    senza di lei si deposita il solo originale e un avviso lo dice. Un formato
    comune assente è una cosa da raccontare, non un errore da sollevare — il
    file di ODM è lì e nessuno l'ha perso.
    """
    try:
        from em_mask_projection.odm import read_odm       # type: ignore
    except Exception:                                      # noqa: BLE001
        return None
    try:
        return read_odm(io.BytesIO(reconstruction)).to_dict()
    except Exception as exc:                               # noqa: BLE001
        log.warning("le camere non si sono lasciate convertire: %s", exc)
        return None
