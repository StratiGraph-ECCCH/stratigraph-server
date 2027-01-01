"""I riscontri dal campo su una frase del frasario — adesso una porta
sull'archivio unico dei riscontri sull'AI (`ai_feedback.py`, 1 gen 2027).

Il frasario ha una casa sola — `stratigraph-templates/phrasebook/` — e due
giri: la consultazione dei partner e **i riscontri dal campo**. Una frase è
`proposed` finché qualcuno non l'ha detta davvero a un microfono, in una stanza
vera, e ha visto se il nodo capiva.

## Dal 1 gennaio 2027 stanno nell'archivio unico

«Questa frase ha funzionato?» è il meccanismo `voice.understand` dei riscontri
sull'AI, con la frase nel riferimento. Questo modulo tiene la forma di prima
per chi la usa (`add`, `rows`, `count`, `as_csv`) e scrive e legge là. Due
cose sono cambiate, tutt'e due per la regola dell'archivio audio (E.D., 29 dic
2026):

* la persona è il suo PARLANTE (`spk-…`, pseudonimo) e non più l'ORCID, anche
  nel CSV per la task force;
* un riscontro non ha più bisogno di `EM_PHRASEBOOK_DIR`: sta nel registro del
  nodo.

## Le righe di prima

`feedback.jsonl` nella cartella del frasario del nodo (`EM_PHRASEBOOK_DIR`) si
legge una volta e si importa, pseudonimo (`ai_feedback._import_legacy`). Il file
resta dov'è e non si scrive più: porta gli ORCID, e buttarlo lo decide chi
gestisce il nodo.
"""

from __future__ import annotations

import json
import os
import pathlib
from typing import Any, Dict, Iterable, List, Optional

from .phrasebook import ENV_LOCAL

#: il nome del file di prima, accanto a `phrases.csv` nella stessa cartella
FILENAME = "feedback.jsonl"

#: le colonne del riscontro come le rende `rows()`, nella forma di prima
COLUMNS = ("phrase_id", "language", "text", "worked", "note", "room",
           "speaker", "at", "tool", "engine")


def folder(environ: Optional[Dict[str, str]] = None) -> Optional[pathlib.Path]:
    env = environ if environ is not None else os.environ
    said = (env.get(ENV_LOCAL) or "").strip()
    return pathlib.Path(said) if said else None


def legacy_path(environ: Optional[Dict[str, str]] = None) -> Optional[pathlib.Path]:
    where = folder(environ)
    return (where / FILENAME) if where else None


def legacy_rows(environ: Optional[Dict[str, str]] = None) -> List[Dict[str, Any]]:
    """Le righe del file di prima. Una riga illeggibile si salta."""
    path = legacy_path(environ)
    if path is None or not path.is_file():
        return []
    out: List[Dict[str, Any]] = []
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                value = json.loads(line)
            except ValueError:
                continue
            if isinstance(value, dict):
                out.append(value)
    return out


def add(row: Dict[str, Any], *, environ: Optional[Dict[str, str]] = None,
        check_switch: bool = False) -> Dict[str, Any]:
    """Scrive un riscontro su una frase nell'archivio unico, come
    `voice.understand`. `row` nella forma di prima (`phrase_id`, `language`,
    `text`, `worked`, `note`, `room`, `orcid`, `tool`, `engine`); l'ORCID serve
    solo a fare il parlante. → la scheda dell'archivio."""
    from . import ai_feedback
    worked = row.get("worked")
    return ai_feedback.give(
        orcid=row.get("orcid"), mechanism="voice.understand",
        verdict=None if worked is None else bool(worked),
        verdict_required=False, comment=row.get("note") or "",
        ref={k: v for k, v in (("phrase", row.get("phrase_id")),
                               ("text", row.get("text"))) if v},
        engine=row.get("engine") or "", tool=row.get("tool") or "",
        language=row.get("language") or "", room=row.get("room") or "",
        client=row.get("client") or "phrasebook-feedback",
        check_switch=check_switch)


def rows(environ: Optional[Dict[str, str]] = None) -> List[Dict[str, Any]]:
    """I riscontri sulle frasi, nella forma di prima (`phrase_id`, `worked`…),
    col parlante al posto dell'ORCID."""
    from . import ai_feedback
    out = []
    for record in ai_feedback.select(mechanism="voice.understand"):
        ref = record.get("ref") or {}
        verdict = record.get("verdict")
        out.append({"phrase_id": str(ref.get("phrase") or ""),
                    "language": record.get("language") or "",
                    "text": ref.get("text") or "",
                    "worked": None if verdict is None else verdict == "up",
                    "note": record.get("comment") or "",
                    "room": record.get("room") or "",
                    "speaker": record.get("speaker"),
                    "at": record.get("at"), "tool": record.get("tool") or "",
                    "engine": record.get("engine") or "",
                    "id": record.get("id")})
    return out


def count(environ: Optional[Dict[str, str]] = None) -> int:
    from . import ai_feedback
    return ai_feedback.count("voice.understand")


def as_csv(known: Iterable[Dict[str, Any]] = (),
           environ: Optional[Dict[str, str]] = None) -> str:
    from . import ai_feedback
    return ai_feedback.as_phrasebook_csv(known)
