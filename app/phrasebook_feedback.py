"""I riscontri dal campo su una frase del frasario.

Il frasario ha una casa sola — `stratigraph-templates/phrasebook/` — e due
giri: la consultazione dei partner (17 dic – 15 gen) e **i riscontri dal
campo**, che sono questo. Una frase è `proposed` finché qualcuno non l'ha detta
davvero a un microfono, in una stanza vera, e ha visto se il nodo capiva.

## Dove stanno, e perché non nel grafo

Accanto alle frasi locali del nodo (`EM_PHRASEBOOK_DIR`), in un file di righe
JSON. Un riscontro non è un fatto dello scavo: è un fatto del VOCABOLARIO, e
metterlo nel grafo di una stanza vorrebbe dire sporcare la documentazione di
uno scavo con il collaudo di uno strumento. Sta sul nodo, accanto alla cosa di
cui parla, e si esporta per la task force (Daniel Tejerina, Domenica Di Ninno,
Elisa Dalla Longa, Simone Berto).

## Il CSV che esce non porta nomi

Le colonne del frasario più quelle del riscontro, e per la persona **l'ORCID e
basta**: un iD è un identificatore pubblico che la persona ha scelto, un nome
in un CSV che gira fra quattro istituzioni è un'altra cosa. Chi vuole sapere
chi è, lo risolve da sé.
"""

from __future__ import annotations

import csv
import io
import json
import os
import pathlib
import threading
import time
from typing import Any, Dict, Iterable, List, Optional

from .phrasebook import ENV_LOCAL

#: il nome del file, accanto a `phrases.csv` nella stessa cartella
FILENAME = "feedback.jsonl"

#: le colonne del riscontro, nell'ordine in cui escono
COLUMNS = ("phrase_id", "language", "text", "worked", "note", "room",
           "orcid", "at", "tool", "engine")

_LOCK = threading.Lock()


def folder(environ: Optional[Dict[str, str]] = None) -> Optional[pathlib.Path]:
    env = environ if environ is not None else os.environ
    said = (env.get(ENV_LOCAL) or "").strip()
    return pathlib.Path(said) if said else None


def _path(environ: Optional[Dict[str, str]] = None) -> Optional[pathlib.Path]:
    where = folder(environ)
    return (where / FILENAME) if where else None


def add(row: Dict[str, Any], *, environ: Optional[Dict[str, str]] = None
        ) -> Dict[str, Any]:
    """Scrive un riscontro e lo rende com'è stato scritto.

    Una riga per riscontro, in coda: due persone che mandano insieme non si
    sovrascrivono, e un file che si corrompe perde l'ultima riga invece di
    tutto. Senza `EM_PHRASEBOOK_DIR` il nodo non ha dove tenerli e lo dice —
    non fa finta di aver scritto.
    """
    path = _path(environ)
    if path is None:
        raise RuntimeError(
            f"this node keeps no phrasebook folder of its own: set {ENV_LOCAL} "
            f"to the directory where its phrases and the field's feedback live")
    clean = {key: row.get(key) for key in COLUMNS}
    clean["at"] = str(clean.get("at") or _now())
    with _LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(clean, ensure_ascii=False) + "\n")
    return clean


def rows(environ: Optional[Dict[str, str]] = None) -> List[Dict[str, Any]]:
    """I riscontri che questo nodo tiene. Una riga illeggibile si salta: un
    file con un refuso in mezzo resta un elenco, non diventa un errore."""
    path = _path(environ)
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


def count(environ: Optional[Dict[str, str]] = None) -> int:
    try:
        return len(rows(environ))
    except OSError:
        return 0


def as_csv(known: Iterable[Dict[str, Any]] = (),
           environ: Optional[Dict[str, str]] = None) -> str:
    """Le colonne del frasario più quelle del riscontro, pronte per la task
    force. `known` sono le frasi comuni: quelle che il riscontro nomina portano
    con sé la loro famiglia e il loro strumento, così chi legge non deve
    tenere due file aperti."""
    by_id: Dict[str, Dict[str, Any]] = {}
    for phrase in known:
        pid = str(phrase.get("id") or "")
        lang = str(phrase.get("language") or "")
        if pid:
            by_id[f"{pid}:{lang}"] = phrase
            by_id.setdefault(pid, phrase)
    header = ["phrase_id", "language", "family", "tool", "phrase_text",
              "said_text", "worked", "note", "room", "orcid", "at", "engine"]
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(header)
    for row in rows(environ):
        pid = str(row.get("phrase_id") or "")
        lang = str(row.get("language") or "")
        phrase = by_id.get(f"{pid}:{lang}") or by_id.get(pid) or {}
        writer.writerow([
            pid, lang,
            str(phrase.get("family") or ""),
            str(row.get("tool") or phrase.get("tool") or ""),
            str(phrase.get("text") or ""),
            str(row.get("text") or ""),
            "" if row.get("worked") is None else ("yes" if row.get("worked") else "no"),
            str(row.get("note") or ""),
            str(row.get("room") or ""),
            # NIENTE NOMI: l'iD basta, e chi vuole il nome lo risolve da sé
            str(row.get("orcid") or ""),
            str(row.get("at") or ""),
            str(row.get("engine") or "")])
    return buffer.getvalue()


def _now() -> str:
    import datetime
    return (datetime.datetime.now(datetime.timezone.utc)
            .replace(microsecond=0).isoformat().replace("+00:00", "Z"))
