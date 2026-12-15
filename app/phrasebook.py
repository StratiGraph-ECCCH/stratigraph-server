"""THE PHRASEBOOK THIS NODE SERVES: which field tools it offers, and which not.

Decided by E.D. on 13 December 2026 (NIGHT MCP2, «le famiglie diventano
strumenti»). What can be asked in the field is written ONCE, in
`stratigraph-templates/phrasebook/`, and travels here compiled: `tools.json`
(the catalogue of the tools, with the terms of their closed vocabularies
inside) and `phrases.json`, vendored by `sync-phrasebook.sh` into
`app/vendor/phrasebook/` — the road the compiled sheets take to StratiField.
This module reads them; it decides nothing about what a tool is.

**Two levels, as for the vocabularies.** The common phrasebook travels with the
image. A node may keep its own phrases — one excavation's, one community's — in
a local folder (`EM_PHRASEBOOK_DIR`, a `phrases.csv` with the columns of the
common one). The node counts them and says how many; the good ones go back to
stratigraph-templates as proposals. A local phrase never adds a tool: a tool is
a verb of the server, and a verb is not added by dropping a file in a folder.

**What the node declares** (`/v1/node`, `em://phrasebook`): the version of the
phrasebook, how many local phrases it has, and which families are available,
which are not, and why.

No YAML here, no new dependency: the compiled form is JSON, and a CSV is read
with the standard library.
"""

from __future__ import annotations

import csv
import json
import os
import pathlib
from typing import Any, Dict, List, Optional, Tuple

#: where `sync-phrasebook.sh` puts the compiled phrasebook
VENDOR_DIR = pathlib.Path(__file__).resolve().parent / "vendor" / "phrasebook"
#: the variable that names a node's own folder of phrases
ENV_LOCAL = "EM_PHRASEBOOK_DIR"
#: what a compiled phrasebook says it is (stratigraph-templates `phrasebook.py`)
FORMAT = "stratigraph-templates/phrasebook"

_cache: Dict[str, Tuple[float, Any]] = {}


class PhrasebookMissing(RuntimeError):
    """The image carries no phrasebook: `sync-phrasebook.sh` was never run."""


def _read_json(path: pathlib.Path) -> Any:
    mtime = path.stat().st_mtime
    hit = _cache.get(str(path))
    if hit and hit[0] == mtime:
        return hit[1]
    told = json.loads(path.read_text(encoding="utf-8"))
    _cache[str(path)] = (mtime, told)
    return told


def catalogue(directory: Optional[pathlib.Path] = None) -> Dict[str, Any]:
    """The compiled catalogue. Raises :class:`PhrasebookMissing` when absent —
    a node must not answer «no tools» for a file it does not have."""
    path = (directory or VENDOR_DIR) / "tools.json"
    if not path.is_file():
        raise PhrasebookMissing(
            f"this build carries no phrasebook ({path}): run ./sync-phrasebook.sh")
    told = _read_json(path)
    if told.get("format") != FORMAT:
        raise PhrasebookMissing(f"{path} is not a compiled phrasebook "
                                f"(format {told.get('format')!r})")
    return told


def phrases(directory: Optional[pathlib.Path] = None) -> List[Dict[str, Any]]:
    path = (directory or VENDOR_DIR) / "phrases.json"
    return list(_read_json(path)) if path.is_file() else []


def tool(name: str) -> Optional[Dict[str, Any]]:
    for one in catalogue().get("tools") or []:
        if one.get("name") == name:
            return one
    return None


def local_phrases(environ: Optional[Dict[str, str]] = None) -> List[Dict[str, str]]:
    """The phrases of THIS node, from `EM_PHRASEBOOK_DIR/phrases.csv`. Empty when
    the node keeps none. A folder that is named and unreadable is an empty list
    and a line in `describe` — the entrance of a node must not fall for a CSV."""
    env = environ if environ is not None else os.environ
    folder = (env.get(ENV_LOCAL) or "").strip()
    if not folder:
        return []
    path = pathlib.Path(folder) / "phrases.csv"
    if not path.is_file():
        return []
    with path.open(encoding="utf-8", newline="") as handle:
        return [row for row in csv.DictReader(handle) if (row.get("text") or "").strip()]


def phrase_known(phrase_id: str, environ: Optional[Dict[str, str]] = None) -> bool:
    """Whether a phrase id is in the common phrasebook or in this node's own.
    `A01` and `A01:it` both name phrase A01 (the second in Italian)."""
    pid, _sep, lang = str(phrase_id or "").partition(":")
    if not pid:
        return False
    for row in phrases():
        if row.get("id") == pid and (not lang or row.get("language") == lang):
            return True
    for row in local_phrases(environ):
        if row.get("phrase_id") == pid and (not lang or row.get("language") == lang):
            return True
    return False


def families(lang: str = "en") -> List[Dict[str, Any]]:
    """Each family, whether it is available on this node, and why not."""
    try:
        cat = catalogue()
    except PhrasebookMissing as exc:
        return [{"id": "", "name": "", "status": "unavailable", "reason": str(exc),
                 "tools": []}]
    by_name = {t["name"]: t for t in cat.get("tools") or []}
    out: List[Dict[str, Any]] = []
    for fam in cat.get("families") or []:
        reason = (fam.get("reason") or {}).get(lang) or (fam.get("reason") or {}).get("en") or ""
        offered = [n for n in fam.get("tools") or []
                   if (by_name.get(n) or {}).get("status") == "available"]
        out.append({"id": fam["id"], "name": fam.get("name") or "",
                    "status": fam.get("status") or "",
                    "reason": reason, "tools": offered})
    return out


def describe(environ: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """What this node declares about its phrasebook — public, like the roles of
    its models: a client must know what it can ask before it asks."""
    env = environ if environ is not None else os.environ
    try:
        cat = catalogue()
        error = ""
    except PhrasebookMissing as exc:
        cat, error = {}, str(exc)
    try:
        local = len(local_phrases(env))
        local_error = ""
    except (OSError, csv.Error, UnicodeDecodeError) as exc:
        local, local_error = 0, f"{ENV_LOCAL}: {exc}"
    try:
        from .phrasebook_feedback import count as _feedback_count
        feedback = _feedback_count(env)
    except Exception:  # noqa: BLE001 — un riscontro illeggibile non chiude la porta
        feedback = 0
    return {"feedback": feedback,
            "version": str(cat.get("phrasebook_version") or ""),
            "digest": str(cat.get("digest") or ""),
            "phrases": int((cat.get("phrases") or {}).get("count") or 0),
            "languages": list((cat.get("phrases") or {}).get("languages") or []),
            "local_phrases": local,
            "families": [{k: f[k] for k in ("id", "name", "status", "reason", "tools")}
                         for f in families()] if cat else [],
            "error": error or local_error}
