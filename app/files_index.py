"""The files a person may read, and the search by descriptors — the DERIVED index.

MICRO-DTC2 (E.D., 25 December 2026, 16:22): «devo poter vedere anche il bucket
intero a me disponibile come utente, facendo anche delle ricerche in base a
quello che mi dicono i descrittori». The listing is `GET /v1/me/files` and
`GET /v1/rooms/{room}/files`; this module is what they search.

## What it is, and what it is not

It is a **derived** table: one row per (source, digest), where a *source* is

* `room:<id>` — what a room's graph says about a file it cites: title,
  description, file name, the units and documents that cite it, the graph
  (site) and the room's title (study), and the rights the graph states;
* `@register` — what the node's resident register says (the act `description`
  of DTC1 writes there);
* `@stamps` — what the stamps say (software, technique, kind of acquisition,
  whether two of them contradict each other);
* `@homes` — where the bytes live (`asset_homes`): the files brought and not
  cited yet are found here.

It is rewritten when its source changes — a room's revision (and title), the
register, a stamp, a home — and it can be thrown away and rebuilt from those
sources at any moment (`rebuild`). Nothing reads it as a truth.

**It is NEVER a permission.** Whether a person may see a row is decided at the
moment of the question by the gates that exist (`main._rights_seen_anywhere`,
`_corpus_gate`, `_participants_gate`), never from here: an index that answered
«may» would be the cache of an embargo, which `digest_index` refuses to be.
The rights stored here are words to SEARCH and to SHOW, not to decide.

## Two archives behind one interface

* **Postgres** (`file_index`, `file_index_source`, created with `CREATE … IF NOT
  EXISTS` like `documents.py`), in the documents' database when there is one;
* **memory**, for the node without Postgres (development, the Pi): the index is
  derived, so a process that starts again rebuilds it from the same archives it
  has today — nothing new to back up.

The same tests run on both (`tests/test_files_index.py`).

## How the search matches

Every word of the question must be found, without regard to accents or case,
also as the START of a word («pod» finds «Pòdere»). The archive pre-selects the
digests whose words, over the sources the caller may read, contain every term
(`candidates`); the exact match — and which fields matched — is decided by
`match`, in Python, on the fields the caller may actually see. The pre-selection
errs wide and never narrow: a row it lets through is judged again.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import unicodedata
import uuid
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

LOG = logging.getLogger("stratigraph.files_index")

REGISTER = "@register"
STAMPS = "@stamps"
HOMES = "@homes"
ROOM_PREFIX = "room:"

#: the kinds a row can be (MICRO-DTC2, point 3)
KINDS = ("model", "photo", "document", "data", "other")

#: where a term can be found, in the order `matched` lists them
FIELDS = ("title", "description", "filename", "unit", "document", "site",
          "study", "author", "software", "technique", "acquisition")

#: how much a hit in each field weighs in the relevance order
WEIGHTS = {"title": 6, "filename": 5, "unit": 4, "document": 4, "description": 3,
           "site": 2, "study": 2, "author": 2, "software": 1, "technique": 1,
           "acquisition": 1}

#: a token of THIS process: a version written by another process (or before a
#: restart) is never taken for current, so the index rebuilds once and is right
PROCESS = uuid.uuid4().hex[:12]


def room_source(room_id: str) -> str:
    return f"{ROOM_PREFIX}{room_id}"


def room_of_source(source: str) -> Optional[str]:
    return source[len(ROOM_PREFIX):] if source.startswith(ROOM_PREFIX) else None


# ── words ────────────────────────────────────────────────────────────────────

_WORD = re.compile(r"[^\W_]+", re.UNICODE)


def fold(text: Any) -> str:
    """Lower case, no accents: «Pòdere» and «PODERE» are one word."""
    decomposed = unicodedata.normalize("NFKD", str(text or ""))
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


def words(text: Any) -> List[str]:
    return _WORD.findall(fold(text))


def terms_of(q: Optional[str]) -> List[str]:
    """The words of a question, once each, in order."""
    return list(dict.fromkeys(words(q or "")))


def _texts(value: Any) -> List[str]:
    if value in (None, ""):
        return []
    if isinstance(value, (list, tuple)):
        out: List[str] = []
        for v in value:
            out.extend(_texts(v))
        return out
    if isinstance(value, dict):
        out = []
        for key in ("name", "label", "orcid", "id"):
            if value.get(key):
                out.append(str(value[key]))
        return out
    return [str(value)]


def searchable(fields: Dict[str, Any]) -> Dict[str, List[str]]:
    """The search fields of ONE row: `{field: [texts]}`."""
    out: Dict[str, List[str]] = {}

    def add(field: str, value: Any) -> None:
        texts = _texts(value)
        if texts:
            out.setdefault(field, []).extend(texts)

    add("title", fields.get("title"))
    add("description", fields.get("description"))
    add("filename", fields.get("filename"))
    add("unit", [u.get("name") or u.get("id") for u in fields.get("units") or []])
    add("document", [d.get("name") or d.get("id") for d in fields.get("documents") or []])
    add("site", fields.get("site"))
    add("study", fields.get("study"))
    add("author", [a.get("name") or a.get("orcid") for a in fields.get("authors") or []])
    add("software", fields.get("software"))
    add("technique", fields.get("technique"))
    add("acquisition", [fields.get("acquisition"), fields.get("dtc_kind")])
    return out


def words_line(fields: Dict[str, Any]) -> str:
    """Every word of a row, one space before each: the archive pre-selects with
    `' ' || term` inside it, which is «a word that starts with term»."""
    found: List[str] = []
    for texts in searchable(fields).values():
        for text in texts:
            found.extend(words(text))
    return (" " + " ".join(dict.fromkeys(found)) + " ") if found else ""


def match(terms: Sequence[str], seen: Dict[str, List[str]]
          ) -> Tuple[bool, List[str], int]:
    """`(all found, matched fields, score)` — every term must be the start of
    some word in some field the caller may see."""
    if not terms:
        return True, [], 0
    folded = {f: [w for t in texts for w in words(t)] for f, texts in seen.items()}
    matched: Set[str] = set()
    score = 0
    for term in terms:
        best = 0
        hit = False
        for field, ws in folded.items():
            exact = any(w == term for w in ws)
            if exact or any(w.startswith(term) for w in ws):
                hit = True
                matched.add(field)
                best = max(best, WEIGHTS.get(field, 1) * (2 if exact else 1))
        if not hit:
            return False, [], 0
        score += best
    return True, [f for f in FIELDS if f in matched], score


# ── what a kind is ───────────────────────────────────────────────────────────

_MODEL_EXT = {"glb", "gltf", "obj", "ply", "fbx", "stl", "3tz", "blend", "las",
              "laz", "e57", "usdz", "usd", "dae", "x3d", "ifc", "b3dm", "pts",
              "xyz", "nxs", "nxz", "3ds", "abc", "splat"}
_PHOTO_EXT = {"jpg", "jpeg", "png", "tif", "tiff", "webp", "heic", "heif",
              "dng", "nef", "cr2", "cr3", "arw", "raf", "orf", "gif", "bmp", "jp2"}
_DOC_EXT = {"pdf", "doc", "docx", "odt", "rtf", "txt", "md", "html", "htm",
            "ppt", "pptx", "odp", "epub", "tex"}
_DATA_EXT = {"csv", "tsv", "json", "geojson", "xlsx", "xls", "ods", "shp",
             "gpkg", "sqlite", "db", "xml", "kml", "kmz", "graphml", "ttl",
             "parquet", "dxf", "gml", "jsonld", "yaml", "yml"}


def kind_of(media_type: Any, filename: Any = "") -> str:
    """model, photo, document, data or other — from the media type, then from
    the extension. **[scelta]** a raster that is a photograph and a raster that
    is an orthophoto cannot be told apart from the bytes' name: both are
    «photo»."""
    mt = str(media_type or "").strip().lower()
    ext = str(filename or "").rsplit(".", 1)[-1].lower() if "." in str(filename or "") else ""
    if mt.startswith("model/") or ext in _MODEL_EXT or "gltf" in mt or "3tz" in mt:
        return "model"
    if mt.startswith("image/") or ext in _PHOTO_EXT:
        return "photo"
    if (mt in ("application/pdf", "text/plain", "text/markdown", "text/html",
               "application/msword", "application/rtf", "application/epub+zip")
            or "wordprocessing" in mt or "opendocument.text" in mt
            or "presentation" in mt or ext in _DOC_EXT):
        return "document"
    if (mt in ("text/csv", "application/json", "application/geo+json",
               "application/xml", "text/xml", "application/x-sqlite3",
               "text/tab-separated-values", "application/vnd.google-earth.kml+xml")
            or "spreadsheet" in mt or mt.endswith("+json") or mt.endswith("+xml")
            or ext in _DATA_EXT):
        return "data"
    return "other"


# ── reading a graph ──────────────────────────────────────────────────────────

def _f(item: Any, *names: str) -> Any:
    if not isinstance(item, dict):
        return None
    for name in names:
        if item.get(name) not in (None, ""):
            return item.get(name)
    return None


def _hex(value: Any) -> str:
    text = str(value or "").strip()
    text = text.rsplit(":", 1)[-1] if ":" in text else text
    text = text.lower()
    return text if re.fullmatch(r"[0-9a-f]{64}", text) else ""


def _sections(document: Any) -> List[Dict[str, Any]]:
    if not isinstance(document, dict):
        return []
    graphs = document.get("graphs")
    if isinstance(graphs, dict):
        return [g for g in graphs.values() if isinstance(g, dict)]
    return [document] if "nodes" in document else []


def _unit_types() -> Set[str]:
    """The stratigraphic types, from s3Dgraphy's own data model — a list kept
    here would miss the day a type is added."""
    try:
        import s3dgraphy
        path = os.path.join(os.path.dirname(s3dgraphy.__file__), "JSON_config",
                            "s3Dgraphy_node_datamodel.json")
        with open(path, encoding="utf-8") as fh:
            model = json.load(fh)
        subtypes = model["stratigraphic_nodes"]["StratigraphicNode"]["subtypes"]
        return {str(k) for k in subtypes} | {"stratigraphic_unit"}
    except Exception:  # noqa: BLE001 — a model that will not read: the classic set
        return {"US", "USVs", "USVn", "SF", "VSF", "USD", "TSU", "SE", "BR", "UL",
                "serSU", "serUSD", "serUSVn", "serUSVs", "serVSF", "RSF", "USN", "USNt"}


UNIT_TYPES = _unit_types()
DOCUMENT_TYPES = {"document"}
#: through these, a unit reaches a file at two steps (US → document → resource,
#: US → model → resource)
_RELAYS = DOCUMENT_TYPES | {"representation_model", "RM", "representation_model_doc",
                            "representation_model_sf", "rm_container"}


def _placeholder(name: str, digest: str, node_id: str) -> bool:
    text = str(name or "").strip()
    return (not text or text == node_id or text == f"{digest[:12]}…"
            or text.lower() == f"sha256:{digest}" or text.lower() == digest)


def _filename(node: Dict[str, Any], data: Dict[str, Any]) -> str:
    for candidate in (data.get("filename"), data.get("file_name"),
                      _f(node, "url"), data.get("url"), data.get("path")):
        text = str(candidate or "").strip()
        if not text or text.lower().startswith("sha256:"):
            continue
        base = re.split(r"[\\/]", text.split("?", 1)[0])[-1]
        if base:
            return base
    name = str(_f(node, "name") or "")
    return name if re.search(r"\.[A-Za-z0-9]{2,5}$", name) else ""


def _resource_rows(document: Any, *, study: str = "",
                   rights: Optional[Dict[str, Dict[str, Any]]] = None,
                   with_neighbours: bool = True) -> Dict[str, Dict[str, Any]]:
    """`{digest: fields}` for every file a graph (or the register) describes."""
    rights = rights or {}
    out: Dict[str, Dict[str, Any]] = {}
    for section in _sections(document):
        nodes = [n for n in section.get("nodes") or [] if isinstance(n, dict)]
        edges = [e for e in section.get("edges") or [] if isinstance(e, dict)]
        site = str(section.get("name") or section.get("graph_id") or "")
        by_id = {str(_f(n, "id", "node_id") or ""): n for n in nodes}
        around: Dict[str, Set[str]] = {}
        if with_neighbours:
            for e in edges:
                s = str(_f(e, "source", "edge_source") or "")
                t = str(_f(e, "target", "edge_target") or "")
                if s and t and s != t:
                    around.setdefault(s, set()).add(t)
                    around.setdefault(t, set()).add(s)

        def type_of(node: Any) -> str:
            return str(_f(node, "node_type", "type") or "")

        def named(node_id: str) -> Dict[str, str]:
            node = by_id.get(node_id) or {}
            return {"id": node_id, "name": str(_f(node, "name") or node_id)}

        for node in nodes:
            data = node.get("data") if isinstance(node.get("data"), dict) else {}
            digest = _hex(data.get("checksum"))
            if not digest:
                continue
            node_id = str(_f(node, "id", "node_id") or "")
            units: Dict[str, Dict[str, str]] = {}
            docs: Dict[str, Dict[str, str]] = {}
            for near in sorted(around.get(node_id, ())):
                kind = type_of(by_id.get(near))
                if kind in UNIT_TYPES:
                    units[near] = named(near)
                elif kind in DOCUMENT_TYPES:
                    docs[near] = named(near)
                if kind in _RELAYS:
                    for far in sorted(around.get(near, ())):
                        if far != node_id and type_of(by_id.get(far)) in UNIT_TYPES:
                            units[far] = named(far)
            name = str(_f(node, "name") or "")
            row = out.setdefault(digest, {"units": [], "documents": []})
            if not row.get("title") and not _placeholder(name, digest, node_id):
                row["title"] = name
            description = str(data.get("description") or _f(node, "description") or "")
            if description and not row.get("description"):
                row["description"] = description
            for key, value in (("filename", _filename(node, data)),
                               ("media_type", data.get("media_type")),
                               ("size", data.get("size")),
                               ("date", data.get("created_at") or data.get("modified_at")),
                               ("site", site)):
                if value not in (None, "") and row.get(key) in (None, ""):
                    row[key] = value
            if study:
                row["study"] = study
            row["units"] = _merge(row["units"], units.values())
            row["documents"] = _merge(row["documents"], docs.values())
    for digest, row in out.items():
        said = rights.get(digest) or {}
        if said:
            if said.get("license") or said.get("license_effective"):
                row["license"] = str(said.get("license") or said.get("license_effective"))
                row["license_is_default"] = bool(said.get("license_is_default"))
            if said.get("embargo"):
                row["embargo"] = str(said["embargo"])
            authors = [{"orcid": str(a.get("orcid") or ""), "name": str(a.get("name") or "")}
                       for a in said.get("authors") or [] if isinstance(a, dict)]
            if authors:
                row["authors"] = authors
        try:
            row["size"] = int(row["size"]) if row.get("size") not in (None, "") else None
        except (TypeError, ValueError):
            row["size"] = None
    return out


def _merge(have: List[Dict[str, str]], more: Iterable[Dict[str, str]]) -> List[Dict[str, str]]:
    seen = {d["id"] for d in have}
    out = list(have)
    for d in more:
        if d["id"] not in seen:
            seen.add(d["id"])
            out.append(d)
    return out


def _rights_of(document: Any) -> Dict[str, Dict[str, Any]]:
    """What the graph states about each digest — by the gate's own reader
    (`digest_index._scan`), so a word shown here is the word the gate reads."""
    from .digest_index import _scan
    try:
        return _scan(document)
    except Exception:  # noqa: BLE001 — words to show, never a verdict
        return {}


def rows_of_room(document: Any, study: str) -> Dict[str, Dict[str, Any]]:
    return _resource_rows(document, study=study, rights=_rights_of(document))


def rows_of_register(document: Any) -> Dict[str, Dict[str, Any]]:
    rows = _resource_rows(document, rights=_rights_of(document), with_neighbours=False)
    for row in rows.values():
        row.pop("units", None)
        row.pop("documents", None)
        row.pop("site", None)
    return rows


def row_of_stamps(entries: Sequence[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """What the stamps of one file say, for the row: how many, whether they
    agree, and the descriptors (software, technique, acquisition)."""
    if not entries:
        return None
    from . import stamp_index

    software: List[str] = []
    techniques: List[str] = []
    kinds: List[str] = []
    acquisition: List[str] = []
    row: Dict[str, Any] = {"stamps": len(entries)}
    latest = entries[-1]
    for entry in list(entries[-1:]) + list(entries[:-1]):     # the latest speaks first
        try:
            stamp = json.loads(bytes(entry["raw"]).decode("utf-8"))
        except Exception:  # noqa: BLE001 — filed means it parsed once
            continue
        mine = stamp.get("self") if isinstance(stamp.get("self"), dict) else {}
        how = stamp.get("how") if isinstance(stamp.get("how"), dict) else {}
        by = stamp.get("by") if isinstance(stamp.get("by"), dict) else {}
        for sw in how.get("software") or []:
            name = sw.get("name") if isinstance(sw, dict) else sw
            if name and str(name) not in software:
                software.append(str(name))
        if how.get("technique") and str(how["technique"]) not in techniques:
            techniques.append(str(how["technique"]))
        if how.get("dtc_kind") and str(how["dtc_kind"]) not in kinds:
            kinds.append(str(how["dtc_kind"]))
        acq = how.get("acquisition") if isinstance(how.get("acquisition"), dict) else {}
        device = acq.get("device")
        for value in (device.get("label") if isinstance(device, dict) else device,
                      acq.get("campaign"), acq.get("lens")):
            if value and str(value) not in acquisition:
                acquisition.append(str(value))
        for key, value in (("title", mine.get("label")),
                           ("description", mine.get("description")),
                           ("media_type", mine.get("media_type")),
                           ("size", (mine.get("measures") or {}).get("size_bytes")
                            if isinstance(mine.get("measures"), dict) else None),
                           ("date", by.get("at"))):
            if value not in (None, "") and row.get(key) in (None, ""):
                row[key] = value
    deposits = [d for e in entries for d in e.get("deposits") or []]
    if deposits and not row.get("date"):
        row["date"] = min(str(d.get("at") or "") for d in deposits) or None
    agree, _found = stamp_index.agreement(entries) if len(entries) > 1 else (None, [])
    row["agree"] = agree
    row["software"] = software
    if techniques:
        row["technique"] = ", ".join(techniques)
    if kinds:
        row["dtc_kind"] = ", ".join(kinds)
    if acquisition:
        row["acquisition"] = ", ".join(acquisition)
    row["covers"] = str(latest.get("covers") or "artifact")
    try:
        row["size"] = int(row["size"]) if row.get("size") not in (None, "") else None
    except (TypeError, ValueError):
        row["size"] = None
    return row


#: what the store's HEAD said about a digest — content-addressed, so it never
#: changes while the bytes exist; kept for the life of the process
_HEADS: Dict[str, Optional[Dict[str, Any]]] = {}


def head_of(digest: str, head: Optional[Callable[[str], Any]]) -> Optional[Dict[str, Any]]:
    if head is None:
        return None
    if digest in _HEADS:
        return _HEADS[digest]
    try:
        meta = head(f"sha256:{digest}")
    except Exception:  # noqa: BLE001 — unknown, asked again next time
        return None
    if meta is not None:
        _HEADS[digest] = {"media_type": str(meta.get("media_type") or ""),
                          "size": meta.get("size")}
    return _HEADS.get(digest)


def row_of_home(digest: str, homes: Any, titles: Dict[str, str],
                head: Optional[Callable[[str], Any]] = None) -> Optional[Dict[str, Any]]:
    """Where the bytes live. A file brought and not cited yet has no other
    source: its media type and size come from the store's HEAD (**[scelta]**,
    once per digest and per process — the content does not change)."""
    try:
        rooms = homes.homes(digest)
        home = homes.home(digest)
        trash = homes.in_trash(digest)
    except Exception:  # noqa: BLE001 — a record that will not read: no row
        return None
    if not rooms and not home and not trash:
        return None
    row: Dict[str, Any] = {"home": home, "rooms": sorted(rooms),
                           "trashed": bool(trash)}
    if trash:
        row["media_type"] = str(trash.get("media_type") or "")
        row["size"] = trash.get("size")
    if home and titles.get(home):
        row["study"] = titles[home]
    if not row.get("media_type"):
        meta = head_of(_hex(digest) or digest, head)
        if meta:
            row["media_type"] = meta.get("media_type") or ""
            if row.get("size") in (None, "") and meta.get("size") is not None:
                row["size"] = meta.get("size")
    return row


def _clean(value: Any) -> Any:
    """No NUL in a jsonb: valid JSON, refused by Postgres."""
    if isinstance(value, str):
        return value.replace("\x00", "")
    if isinstance(value, list):
        return [_clean(v) for v in value]
    if isinstance(value, dict):
        return {str(k).replace("\x00", ""): _clean(v) for k, v in value.items()}
    return value


# ── the two archives ─────────────────────────────────────────────────────────

class _Archive:
    """One row per (source, digest): `fields` to show, `words` to pre-select."""

    def version(self, source: str) -> Optional[str]:  # pragma: no cover — abstract
        raise NotImplementedError

    def sources(self) -> Dict[str, str]:  # pragma: no cover
        raise NotImplementedError

    def replace(self, source: str, version: str, rows: Dict[str, Dict[str, Any]]) -> None:
        raise NotImplementedError  # pragma: no cover

    def patch(self, source: str, version: str,
              rows: Dict[str, Optional[Dict[str, Any]]]) -> None:
        raise NotImplementedError  # pragma: no cover

    def drop(self, source: str) -> None:  # pragma: no cover
        raise NotImplementedError

    def clear(self) -> None:  # pragma: no cover
        raise NotImplementedError

    def candidates(self, terms: Sequence[str], sources: Optional[Collection_]
                   ) -> Dict[str, Dict[str, Dict[str, Any]]]:
        raise NotImplementedError  # pragma: no cover

    def rows_for(self, digests: Sequence[str]) -> Dict[str, Dict[str, Dict[str, Any]]]:
        raise NotImplementedError  # pragma: no cover

    def count(self) -> Dict[str, int]:  # pragma: no cover
        raise NotImplementedError


Collection_ = Any


class InMemoryFilesIndex(_Archive):
    """The node without Postgres. Derived: a restart rebuilds it."""

    def __init__(self) -> None:
        self._rows: Dict[str, Dict[str, Tuple[Dict[str, Any], str]]] = {}
        self._versions: Dict[str, str] = {}
        self._lock = threading.Lock()

    def version(self, source):
        with self._lock:
            return self._versions.get(source)

    def sources(self):
        with self._lock:
            return dict(self._versions)

    def replace(self, source, version, rows):
        built = {d: (_clean(f), words_line(_clean(f))) for d, f in rows.items()}
        with self._lock:
            self._rows[source] = built
            self._versions[source] = version

    def patch(self, source, version, rows):
        with self._lock:
            have = self._rows.setdefault(source, {})
            for digest, fields in rows.items():
                if fields is None:
                    have.pop(digest, None)
                else:
                    have[digest] = (_clean(fields), words_line(_clean(fields)))
            self._versions[source] = version

    def drop(self, source):
        with self._lock:
            self._rows.pop(source, None)
            self._versions.pop(source, None)

    def clear(self):
        with self._lock:
            self._rows.clear()
            self._versions.clear()

    def candidates(self, terms, sources):
        with self._lock:
            by_digest: Dict[str, Dict[str, Dict[str, Any]]] = {}
            line: Dict[str, List[str]] = {}
            for source, rows in self._rows.items():
                for digest, (fields, ws) in rows.items():
                    by_digest.setdefault(digest, {})[source] = fields
                    if terms and (sources is None or source in sources):
                        line.setdefault(digest, []).append(ws)
        if not terms:
            return by_digest
        out = {}
        for digest, ws in line.items():
            joined = "".join(ws)
            if all(f" {t}" in joined for t in terms):
                out[digest] = by_digest[digest]
        return out

    def rows_for(self, digests):
        wanted = set(digests)
        with self._lock:
            out: Dict[str, Dict[str, Dict[str, Any]]] = {}
            for source, rows in self._rows.items():
                for digest in wanted.intersection(rows):
                    out.setdefault(digest, {})[source] = rows[digest][0]
        return out

    def count(self):
        with self._lock:
            return {"sources": len(self._versions),
                    "rows": sum(len(r) for r in self._rows.values())}


def schema_sql() -> str:
    return """
CREATE TABLE IF NOT EXISTS file_index_source (
    source     text PRIMARY KEY,
    version    text NOT NULL,
    built_at   timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS file_index (
    source  text  NOT NULL,
    digest  text  NOT NULL,
    fields  jsonb NOT NULL,
    words   text  NOT NULL DEFAULT '',
    PRIMARY KEY (source, digest)
);
CREATE INDEX IF NOT EXISTS file_index_digest ON file_index (digest);
"""


class PostgresFilesIndex(_Archive):
    """The index in the documents' database. Every write replaces what a source
    said, in one transaction; the search pre-selects in SQL."""

    def __init__(self, pool: Any) -> None:
        self._pool = pool
        with pool.connection() as conn:
            conn.execute(schema_sql())
            conn.commit()

    @property
    def pool(self) -> Any:
        return self._pool

    def version(self, source):
        with self._pool.connection() as conn:
            row = conn.execute("SELECT version FROM file_index_source WHERE source = %s",
                               (source,)).fetchone()
            conn.rollback()
        return row[0] if row else None

    def sources(self):
        with self._pool.connection() as conn:
            rows = conn.execute("SELECT source, version FROM file_index_source").fetchall()
            conn.rollback()
        return {s: v for s, v in rows}

    def _write(self, conn: Any, source: str, rows: Dict[str, Optional[Dict[str, Any]]]) -> None:
        gone = [d for d, f in rows.items() if f is None]
        if gone:
            conn.execute("DELETE FROM file_index WHERE source = %s AND digest = ANY(%s)",
                         (source, gone))
        present = [(source, d, json.dumps(_clean(f), ensure_ascii=False), words_line(_clean(f)))
                   for d, f in rows.items() if f is not None]
        if present:
            with conn.cursor() as cur:
                cur.executemany(
                    "INSERT INTO file_index (source, digest, fields, words) "
                    "VALUES (%s, %s, %s::jsonb, %s) ON CONFLICT (source, digest) "
                    "DO UPDATE SET fields = EXCLUDED.fields, words = EXCLUDED.words",
                    present)

    def _mark(self, conn: Any, source: str, version: str) -> None:
        conn.execute("INSERT INTO file_index_source (source, version) VALUES (%s, %s) "
                     "ON CONFLICT (source) DO UPDATE SET version = EXCLUDED.version, "
                     "built_at = now()", (source, version))

    def replace(self, source, version, rows):
        with self._pool.connection() as conn:
            conn.execute("DELETE FROM file_index WHERE source = %s", (source,))
            self._write(conn, source, dict(rows))
            self._mark(conn, source, version)
            conn.commit()

    def patch(self, source, version, rows):
        with self._pool.connection() as conn:
            self._write(conn, source, dict(rows))
            self._mark(conn, source, version)
            conn.commit()

    def drop(self, source):
        with self._pool.connection() as conn:
            conn.execute("DELETE FROM file_index WHERE source = %s", (source,))
            conn.execute("DELETE FROM file_index_source WHERE source = %s", (source,))
            conn.commit()

    def clear(self):
        with self._pool.connection() as conn:
            conn.execute("DELETE FROM file_index")
            conn.execute("DELETE FROM file_index_source")
            conn.commit()

    def _gather(self, conn: Any, where: str, args: Tuple[Any, ...]
                ) -> Dict[str, Dict[str, Dict[str, Any]]]:
        out: Dict[str, Dict[str, Dict[str, Any]]] = {}
        for source, digest, fields in conn.execute(
                f"SELECT source, digest, fields FROM file_index {where}", args):
            out.setdefault(digest, {})[source] = fields
        return out

    def candidates(self, terms, sources):
        with self._pool.connection() as conn:
            if not terms:
                out = self._gather(conn, "", ())
            else:
                # every term, as the start of a word, in the words of the sources
                # the caller may read — aggregated per digest, because two terms
                # may be found in two different sources
                having = " AND ".join(["strpos(string_agg(words, ''), %s) > 0"] * len(terms))
                args: List[Any] = []
                where = ""
                if sources is not None:
                    where = "WHERE source = ANY(%s)"
                    args.append(list(sources))
                args.extend(f" {t}" for t in terms)
                digests = [r[0] for r in conn.execute(
                    f"SELECT digest FROM file_index {where} GROUP BY digest "
                    f"HAVING {having}", tuple(args))]
                out = self._gather(conn, "WHERE digest = ANY(%s)", (digests,)) if digests else {}
            conn.rollback()
        return out

    def rows_for(self, digests):
        if not digests:
            return {}
        with self._pool.connection() as conn:
            out = self._gather(conn, "WHERE digest = ANY(%s)", (list(digests),))
            conn.rollback()
        return out

    def count(self):
        with self._pool.connection() as conn:
            sources = conn.execute("SELECT count(*) FROM file_index_source").fetchone()[0]
            rows = conn.execute("SELECT count(*) FROM file_index").fetchone()[0]
            conn.rollback()
        return {"sources": int(sources), "rows": int(rows)}


def index_from_env(environ: Optional[Dict[str, str]] = None) -> _Archive:
    """Postgres when the documents live there (sharing the snapshot store's pool
    when it points at the same database), else memory."""
    env = environ if environ is not None else os.environ
    from . import documents as docs

    dsn = docs.dsn_from_env(env)
    if dsn:
        pool = None
        try:
            from . import ws as _ws
            store = getattr(_ws, "SNAPSHOT_STORE", None)
            if getattr(store, "dsn", None) == dsn:
                pool = store.pool
        except Exception:  # noqa: BLE001 — a pool of our own
            pool = None
        return PostgresFilesIndex(pool if pool is not None else docs.open_pool(dsn))
    return InMemoryFilesIndex()


def describe(index: Any) -> str:
    return {
        "InMemoryFilesIndex": "memory (derived — rebuilt after a restart)",
        "PostgresFilesIndex": "postgres (file_index, file_index_source)",
    }.get(type(index).__name__, type(index).__name__)


INDEX: Optional[_Archive] = None
_INDEX_LOCK = threading.Lock()


def index() -> _Archive:
    global INDEX
    if INDEX is None:
        with _INDEX_LOCK:
            if INDEX is None:
                INDEX = index_from_env()
    return INDEX


# ── keeping it in step: what changed since the last question ────────────────
#
# A room says it changed through `Room.revision` (and its title through the
# register of rooms): asked at every question, like `digest_index`. The register,
# the stamps and the homes say it through `touch()`, called where they are
# written. A touch on a digest rewrites that digest only; a store replaced (a
# test, a restart) is seen by its identity and rewrites the whole source.

_TOUCH_LOCK = threading.Lock()
_GENERATION: Dict[str, int] = {REGISTER: 0, STAMPS: 0, HOMES: 0}
_DIRTY: Dict[str, Set[str]] = {STAMPS: set(), HOMES: set()}
_REFRESH_LOCK = threading.Lock()


def touch(source: str, digest: Optional[str] = None) -> None:
    """Something a source says has changed. Never raises: the index is derived,
    and a write that worked must not fail because its echo did not."""
    try:
        with _TOUCH_LOCK:
            _GENERATION[source] = _GENERATION.get(source, 0) + 1
            h = _hex(digest)
            if h and source in _DIRTY:
                _DIRTY[source].add(h)
    except Exception:  # noqa: BLE001
        pass


def _token(source: str, store: Any) -> str:
    with _TOUCH_LOCK:
        gen = _GENERATION.get(source, 0)
    return f"{PROCESS}:{id(store)}:{gen}"


def _same_store(version: Optional[str], store: Any) -> bool:
    if not version:
        return False
    parts = version.split(":")
    return len(parts) == 3 and parts[0] == PROCESS and parts[1] == str(id(store))


def room_version(room: Any, title: str) -> str:
    import hashlib
    t = hashlib.sha256(title.encode("utf-8")).hexdigest()[:8]
    return f"{PROCESS}:{getattr(room, 'instance', '')}:{getattr(room, 'revision', '')}:{t}"


def refresh(*, rooms: Dict[str, Tuple[Any, str]], register: Any,
            stamp_digests: Callable[[], Iterable[str]],
            stamps_of: Callable[[str], List[Dict[str, Any]]],
            stamp_store: Any, homes: Any, titles: Dict[str, str],
            head: Optional[Callable[[str], Any]] = None) -> Dict[str, Any]:
    """Bring the index in step with its sources. Synchronous: called in a worker
    thread, never on the event loop (a room walk can take seconds).

    `rooms` is `{room_id: (Room, title)}` for every room that READ; a room that
    did not read is absent, and its source is LEFT as it was — what it said last
    is still a word to search, and the gate (which reads the room itself) will
    refuse its files if the room cannot be read. Rooms that no longer exist are
    dropped.
    """
    archive = index()
    done = {"rooms": 0, "register": False, "stamps": 0, "homes": 0}
    with _REFRESH_LOCK:
        known = archive.sources()
        for room_id, (room, title) in rooms.items():
            source = room_source(room_id)
            version = room_version(room, title)
            if known.get(source) == version:
                continue
            try:
                rows = rows_of_room(room.document, title or room_id)
            except Exception:  # noqa: BLE001 — unreadable now: keep what was said
                LOG.warning("files index: room %s did not read", room_id)
                continue
            # the walk may run while the event loop writes: a moved revision is a
            # mixture, not an answer — the next question rebuilds it
            if room_version(room, title) != version:
                continue
            archive.replace(source, version, rows)
            done["rooms"] += 1
        alive = {room_source(r) for r in rooms}
        for source in known:
            rid = room_of_source(source)
            if rid is not None and source not in alive and rid not in _UNREAD_HOLD:
                archive.drop(source)

        token = _token(REGISTER, register)
        if known.get(REGISTER) != token:
            try:
                document = register.read()
                archive.replace(REGISTER, token, rows_of_register(document))
                done["register"] = True
            except Exception:  # noqa: BLE001
                LOG.warning("files index: the register did not read")

        token = _token(STAMPS, stamp_store)
        with _TOUCH_LOCK:
            dirty = set(_DIRTY[STAMPS])
            _DIRTY[STAMPS].clear()
        if not _same_store(known.get(STAMPS), stamp_store):
            rows = {}
            for digest in stamp_digests():
                row = row_of_stamps(stamps_of(digest))
                if row is not None:
                    rows[digest] = row
            archive.replace(STAMPS, token, rows)
            done["stamps"] = len(rows)
        elif known.get(STAMPS) != token or dirty:
            archive.patch(STAMPS, token, {d: row_of_stamps(stamps_of(d)) for d in dirty})
            done["stamps"] = len(dirty)

        import hashlib
        titles_sig = hashlib.sha256(json.dumps(sorted(titles.items())).encode()).hexdigest()[:8]
        token = _token(HOMES, homes) + f":{titles_sig}"
        with _TOUCH_LOCK:
            dirty = set(_DIRTY[HOMES])
            _DIRTY[HOMES].clear()
        have = known.get(HOMES)
        same = bool(have) and have.rsplit(":", 1)[0].split(":")[:2] == [PROCESS, str(id(homes))] \
            and have.rsplit(":", 1)[-1] == titles_sig
        if not same:
            rows = {}
            try:
                listed = homes.digests()
            except Exception:  # noqa: BLE001
                listed = []
            for digest in listed:
                row = row_of_home(digest, homes, titles, head)
                if row is not None:
                    rows[_hex(digest) or digest] = row
            archive.replace(HOMES, token, rows)
            done["homes"] = len(rows)
        elif have != token or dirty:
            archive.patch(HOMES, token, {d: row_of_home(d, homes, titles, head) for d in dirty})
            done["homes"] = len(dirty)
    return done


#: rooms whose document did not read at the last refresh: their rows are kept
_UNREAD_HOLD: Set[str] = set()


def hold_unread(room_ids: Iterable[str]) -> None:
    _UNREAD_HOLD.clear()
    _UNREAD_HOLD.update(room_ids)


def rebuild(**sources: Any) -> Dict[str, Any]:
    """From zero: the archive emptied, every source read again."""
    index().clear()
    return refresh(**sources)
