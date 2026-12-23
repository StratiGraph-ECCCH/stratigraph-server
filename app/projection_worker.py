"""IL PROCESSO A PARTE che fa la proiezione, e poi muore con la sua memoria.

Misurato il 22 dicembre 2026 (macchina a 2 core, Ilici, 584 000 facce): una
traccia e una foto ridisegnata costano 0,6 s e 230 MB con Embree, 3,9 s e
356 MB con il motore interno. Una mesh da 2,4 milioni di facce arriva a 1,3 GB
con il motore interno e tiene occupato Python finché non ha finito.

Un server che ospita stanze non può permettersi di diventare quel processo: la
memoria non torna indietro del tutto, e per tutto il tempo del calcolo le altre
stanze aspettano. Perciò il calcolo vive qui, in un processo che nasce per un
lavoro solo, scrive i suoi file in una cartella e se ne va. Il padre deposita
quei file e non vede mai un array.

Parla per iscritto: un piano JSON sullo standard input, un risultato JSON sullo
standard output. Nessuna rete, nessun deposito, nessun grafo — solo file.
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any, Dict, List


def _mask_from_polygon(points, width: int, height: int):
    """Il contorno disegnato da una persona, in pixel della foto ORIGINALE.

    I punti arrivano in frazioni del lato (0–1): è l'unica forma che sopravvive
    a una miniatura, a un ritaglio e a un telefono che mostra la foto più
    piccola di com'è. Si moltiplicano per la misura che la camera dichiara,
    che è quella della foto che il motore ha visto.
    """
    import numpy as np
    from PIL import Image, ImageDraw

    tela = Image.new("1", (width, height), 0)
    if len(points) >= 3:
        ImageDraw.Draw(tela).polygon(
            [(float(x) * width, float(y) * height) for x, y in points], fill=1)
    return np.asarray(tela, dtype=bool)


def _mask_from_png(path: str, width: int, height: int):
    """Una maschera corretta a mano, o disegnata da un modello.

    Si porta alla misura della foto quando non ci combacia: chi corregge lo fa
    spesso su una copia più piccola, e rifiutare quel PNG significherebbe
    buttare via il gesto di una persona per un fatto di pixel.
    """
    import numpy as np
    from PIL import Image

    img = Image.open(path).convert("L")
    if img.size != (width, height):
        img = img.resize((width, height), Image.NEAREST)
    return np.asarray(img) > 127


def redraw_size(width: int, height: int, max_side: int):
    """La misura con cui si ridisegna una maschera, e il rapporto con la foto.

    Ridurre è una scelta di costo, non di qualità del risultato: la regione è
    la stessa, cambia solo quanti pixel la raccontano. `max_side` a zero, o una
    foto già più piccola, lasciano tutto com'è.
    """
    if max_side <= 0 or max(width, height) <= max_side:
        return width, height
    fattore = max_side / float(max(width, height))
    return max(1, int(round(width * fattore))), max(1, int(round(height * fattore)))


def main() -> int:
    piano: Dict[str, Any] = json.load(sys.stdin)
    import numpy as np                                        # noqa: F401
    from PIL import Image
    from em_mask_projection.camera import CameraSet
    from em_mask_projection.geometry import Geometry
    from em_mask_projection.projection import Params, draw, project
    from em_mask_projection.record import save_region

    uscita = piano["out"]
    os.makedirs(os.path.join(uscita, "masks"), exist_ok=True)

    geometria = Geometry.load(piano["mesh"])
    with open(piano["cameras"], encoding="utf-8") as fh:
        camere = CameraSet.from_dict(json.load(fh))

    # ── le maschere che VOTANO ────────────────────────────────────────────────
    #
    # Solo quelle che vengono da una persona. Una maschera vuota è un voto
    # contrario — «guardo quel punto, e sta fuori» — e perciò una foto che
    # nessuno ha guardato non entra qui: tacere non è dire di no.
    maschere: Dict[str, Any] = {}
    origine: Dict[str, str] = {}
    senza_camera: List[str] = []
    for nome, come in (piano.get("masks") or {}).items():
        try:
            camera = camere[nome]
        except KeyError:
            senza_camera.append(nome)
            continue
        larghezza, altezza = camera.calibration.width, camera.calibration.height
        if come.get("png"):
            maschere[camera.id] = _mask_from_png(come["png"], larghezza, altezza)
        else:
            maschere[camera.id] = _mask_from_polygon(come.get("polygon") or [],
                                                     larghezza, altezza)
        origine[camera.id] = come.get("from") or "person"

    if not maschere:
        print(json.dumps({"error": "no mask could be placed on a camera: "
                                   + (", ".join(senza_camera) or "nothing was sent"),
                          "without_camera": senza_camera}))
        return 2

    prove = project(geometria, camere, maschere, Params(**(piano.get("params") or {})))
    regione = prove.region()

    nome = piano["name"]
    save_region(uscita, nome, regione, prove,
                launched_by=piano["launched_by"],
                cameras=camere.source or None,
                frame_to_world=camere.frame_to_world, crs=camere.crs)

    # ── e come la vedono le altre foto ───────────────────────────────────────
    #
    # Una maschera disegnata dal modello è una CONSEGUENZA della regione, non
    # una prova: va mostrata a chi era sul campo, e vota soltanto dopo che
    # qualcuno l'ha tenuta o corretta (allora torna in `masks`, come persona).
    #
    # SI RIDISEGNA PIÙ PICCOLO, e si dice di quanto (23 dic 2026). `draw` tira
    # un raggio per pixel: a 4320 × 2880, senza Embree (che su ARM non esiste —
    # né sul Mac né sul Raspberry), una foto costa una cinquantina di secondi,
    # e diciotto costano un quarto d'ora. A un quarto del lato costano sedici
    # volte meno, e su un telefono in cantiere la maschera è la stessa. Il
    # prezzo è che il file NON è a piena risoluzione: perciò ogni maschera
    # porta scritta la sua misura e quella della foto da cui viene, e chi la
    # usa non deve indovinare.
    lato = int(piano.get("redraw_max_side") or 0)
    disegnate: List[Dict[str, Any]] = []
    for camera in camere:
        if camera.id in maschere:
            continue
        piena = (camera.calibration.width, camera.calibration.height)
        larghezza, altezza = redraw_size(piena[0], piena[1], lato)
        try:
            vista = draw(regione, camera, larghezza, altezza)
        except Exception as exc:                              # noqa: BLE001
            disegnate.append({"camera": camera.id, "image": camera.image,
                              "error": str(exc)})
            continue
        if not vista.any():
            continue                     # la regione non si vede: niente da mostrare
        percorso = os.path.join(uscita, "masks", f"{camera.id}.png")
        Image.fromarray((vista * 255).astype("uint8"), mode="L").save(percorso)
        disegnate.append({"camera": camera.id, "image": camera.image,
                          "file": percorso, "pixels": int(vista.sum()),
                          "size": [larghezza, altezza],
                          #: la misura della foto vera, perché questa maschera
                          #: può essere una sua riduzione
                          "of_size": [piena[0], piena[1]],
                          "reduced": [larghezza, altezza] != list(piena),
                          "from": "model"})

    print(json.dumps({
        "name": nome,
        "shape": os.path.join(uscita, nome + ".ply"),
        "record": os.path.join(uscita, nome + ".json"),
        "faces": len(regione),
        "area": regione.area,
        "seconds": round(prove.seconds, 3),
        "voted": [{"camera": cid, "from": origine.get(cid, "person"),
                   **{k: v for k, v in (prove.views.get(cid) or {}).items()}}
                  for cid in maschere],
        "drawn": disegnate,
        "without_camera": senza_camera,
    }))
    return 0


if __name__ == "__main__":                                    # pragma: no cover
    sys.exit(main())
