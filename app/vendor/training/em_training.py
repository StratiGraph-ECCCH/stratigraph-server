"""MICRO-PT61 (E.D., 18 Dec 2026) · THE TRAINING OF EMSTUDIO, THE BRIDGE'S HALF.

The lessons are data (em-academy ``training/``: a ``percorso.yaml``, one folder
per lesson with its ``lezione.yaml``, ``partenza.em.json``, ``immagini/``),
packed into one ``.emtraining`` zip. EMStudio's engine is written once; the
bridge does two things for it, and only these:

* :func:`read_package` — the zip (from the page's bytes, or fetched from an
  address by :func:`fetch_package`) read into JSON: the manifest, the
  percorso, each lesson with its starting graph and its images as data URLs.
  The page has no YAML and no zip reader, and does not need one.
* :func:`check` — the SEVEN CONDITIONS of the specification (§5) asked of
  s3Dgraphy on the graph the student is drawing: ``nodo``, ``arco`` (read in
  s3Dgraphy's canonical form — ``is_before`` is ``is_after`` with the ends
  swapped, a symmetric edge holds both ways: the connections datamodel's
  ``get_connections_datamodel``), ``arco_assente``, ``in_epoca`` (the birth
  epoch, ``unit_life``), ``vive_in`` (``unit_life.lives_in``, the rule of the
  continuity node), ``catena`` (property → combiner? → extractor → document,
  each step an edge the datamodel reads canonically) and ``selezione``.

s3Dgraphy says whether a condition is TRUE; the words said to the student
(«bravo», «correggi») are the lesson's, in the page's language. Nothing here
writes the graph.

MICRO-PT110 (E.D., 25 Dec 2026) · ONE ENGINE, TWO HOUSES. The same file runs
in the desktop's bridge and in the StratiGraph node (``/v1/training/*``, taken
as it is by an alignment script, as the phrasebook is): it imports nothing of
the bridge — Python's standard library and s3Dgraphy only. :func:`answer` is
the whole contract, ``(path, body) → (status, JSON)``, the same shapes for
both; the house gives it, when it has them, a way to download an address
(``fetch``, the bridge) and a way to find a package by its id (``resolve``,
the node's store, or the online catalogue). A node passes no ``fetch``: it
opens only the packages of its own store, never an address it is given.
Its version is :data:`ENGINE_VERSION`; the shapes are fixed by
``frontend/testdata/training-contract.json`` (``tools/training_contract.py``).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import io
import json
import mimetypes
import posixpath
import re
import unicodedata
import zipfile
from typing import Any, Dict, Iterable, List, Optional, Tuple

#: MICRO-PT110 · the version of this engine (the bridge and the node say it in
#: every answer of /training/open and /training/check, ``engine``): a change
#: of the shapes raises the major, a condition read better the minor
ENGINE_VERSION = "1.1.0"
#: the catalogue an app reads (em-training's, public: MICRO-PT95)
CATALOGUE_URL = "https://raw.githubusercontent.com/ExtendedMatrix/em-training/main/catalogo.json"

#: the seven conditions the engine knows (specification §5); a lesson that
#: names another is refused when the package is read, not at the student's
#: first gesture
CONDITIONS = ("nodo", "arco", "arco_assente", "in_epoca", "vive_in", "catena", "selezione")
#: the three kinds of step (specification §4)
STEP_KINDS = ("gesto", "rappresenta", "domanda")

MAX_PACKAGE = 64 * 1024 * 1024
MAX_IMAGE = 12 * 1024 * 1024
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"}


# ── YAML ─────────────────────────────────────────────────────────────────────
#
# PyYAML when this Python has it (the desktop's sidecar does: build-bridge.sh
# requires it); otherwise the small reader below, enough for the lessons'
# YAML — block mappings and sequences, flow mappings and sequences on one or
# more lines, plain and quoted scalars, ``|`` and ``>`` blocks, comments. A
# construct it does not know is an error with its line, never a guess.

class YamlError(ValueError):
    pass


def load_yaml(text: str) -> Any:
    try:
        import yaml  # type: ignore
    except Exception:  # pragma: no cover — depends on the machine
        return MiniYaml(text).load()
    return yaml.safe_load(text)


_INT = re.compile(r"^[-+]?\d+$")
_FLOAT = re.compile(r"^[-+]?(\d+\.\d*|\.\d+|\d+)([eE][-+]?\d+)?$")


def _plain(s: str) -> Any:
    v = s.strip()
    if v in ("", "~", "null", "Null", "NULL"):
        return None
    if v in ("true", "True", "TRUE"):
        return True
    if v in ("false", "False", "FALSE"):
        return False
    if _INT.match(v):
        return int(v)
    if _FLOAT.match(v) and any(c.isdigit() for c in v):
        return float(v)
    return v


def _strip_comment(line: str) -> str:
    """The line without its ``# comment`` (a ``#`` at the start or after a
    blank, outside quotes)."""
    q = None
    for i, c in enumerate(line):
        if q:
            if c == q:
                # '' inside single quotes is an escaped quote
                if q == "'" and i + 1 < len(line) and line[i + 1] == "'":
                    continue
                q = None
            elif c == "\\" and q == '"':
                continue
        elif c in ("'", '"'):
            # a quote opens a scalar only at its start (after a blank, [ { , : -)
            prev = line[:i].rstrip()[-1:] if line[:i].strip() else ""
            if not line[:i].strip() or prev in ("[", "{", ",", ":", "-") or line[i - 1] in " \t":
                q = c
        elif c == "#" and (i == 0 or line[i - 1] in " \t"):
            return line[:i].rstrip()
    return line.rstrip()


class _Flow:
    """A flow collection (``{…}`` / ``[…]``) or a quoted scalar, char by char."""

    def __init__(self, text: str, line: int):
        self.s, self.i, self.line = text, 0, line

    def err(self, msg: str) -> YamlError:
        return YamlError(f"line {self.line}: {msg} (near «{self.s[max(0, self.i - 12):self.i + 12]}»)")

    def ws(self) -> None:
        while self.i < len(self.s) and self.s[self.i] in " \t\n\r":
            self.i += 1

    def value(self, stops: str) -> Any:
        self.ws()
        if self.i >= len(self.s):
            return None
        c = self.s[self.i]
        if c == "{":
            return self.mapping()
        if c == "[":
            return self.sequence()
        if c in ("'", '"'):
            return self.quoted()
        start = self.i
        while self.i < len(self.s):
            c = self.s[self.i]
            if c == ":":
                # a colon ends a key only before a blank or the end of the
                # value: «palette:US» is one plain scalar
                if ":" in stops and (self.i + 1 >= len(self.s) or self.s[self.i + 1] in " \n,]}"):
                    break
            elif c in stops:
                break
            self.i += 1
        return _plain(self.s[start:self.i])

    def quoted(self) -> str:
        q = self.s[self.i]
        self.i += 1
        out = []
        while True:
            if self.i >= len(self.s):
                raise self.err("a quoted text is not closed")
            c = self.s[self.i]
            if q == "'" and c == "'":
                if self.s[self.i + 1:self.i + 2] == "'":
                    out.append("'")
                    self.i += 2
                    continue
                self.i += 1
                return "".join(out)
            if q == '"' and c == '"':
                self.i += 1
                return "".join(out)
            if q == '"' and c == "\\":
                n = self.s[self.i + 1:self.i + 2]
                if n == "u":
                    out.append(chr(int(self.s[self.i + 2:self.i + 6], 16)))
                    self.i += 6
                    continue
                out.append({"n": "\n", "t": "\t", '"': '"', "\\": "\\", "/": "/", "0": "\0"}.get(n, n))
                self.i += 2
                continue
            if c == "\n":
                # a folded line inside quotes: one space
                out.append(" ")
                self.i += 1
                self.ws()
                continue
            out.append(c)
            self.i += 1

    def mapping(self) -> Dict[str, Any]:
        self.i += 1
        out: Dict[str, Any] = {}
        while True:
            self.ws()
            if self.i >= len(self.s):
                raise self.err("a { is not closed")
            if self.s[self.i] == "}":
                self.i += 1
                return out
            key = self.value(":,}")
            self.ws()
            if self.i < len(self.s) and self.s[self.i] == ":":
                self.i += 1
                val = self.value(",}")
            else:
                val = None
            out[str(key)] = val
            self.ws()
            if self.i < len(self.s) and self.s[self.i] == ",":
                self.i += 1

    def sequence(self) -> List[Any]:
        self.i += 1
        out: List[Any] = []
        while True:
            self.ws()
            if self.i >= len(self.s):
                raise self.err("a [ is not closed")
            if self.s[self.i] == "]":
                self.i += 1
                return out
            start = self.i
            val = self.value(":,]")
            self.ws()
            # a single-pair mapping inside a sequence: [a: 1, b]
            if self.i < len(self.s) and self.s[self.i] == ":" and not isinstance(val, (dict, list)):
                self.i += 1
                val = {str(val): self.value(",]")}
            out.append(val)
            self.ws()
            if self.i < len(self.s) and self.s[self.i] == ",":
                self.i += 1
            elif self.i == start:
                raise self.err("unexpected character")


def _balanced(text: str) -> bool:
    depth, q = 0, None
    i = 0
    while i < len(text):
        c = text[i]
        if q:
            if c == "\\" and q == '"':
                i += 2
                continue
            if c == q:
                q = None
        elif c in "'\"":
            q = c
        elif c in "[{":
            depth += 1
        elif c in "]}":
            depth -= 1
        i += 1
    return depth <= 0 and q is None


class MiniYaml:
    def __init__(self, text: str):
        self.rows: List[Tuple[int, str, int]] = []   # (indent, content, line number)
        self.raw = text.replace("\r\n", "\n").replace("\t", "  ").split("\n")
        for n, line in enumerate(self.raw, 1):
            if line.strip() in ("---", "..."):
                continue
            body = _strip_comment(line)
            if not body.strip():
                continue
            self.rows.append((len(body) - len(body.lstrip(" ")), body.strip(), n))
        self.k = 0

    def load(self) -> Any:
        if not self.rows:
            return None
        v = self.block(self.rows[0][0])
        if self.k < len(self.rows):
            raise YamlError(f"line {self.rows[self.k][2]}: unexpected indentation")
        return v

    def block(self, indent: int) -> Any:
        ind, content, _ = self.rows[self.k]
        if content.startswith("- ") or content == "-":
            return self.seq(indent)
        if self._key(content) is None:
            # a bare scalar or a flow collection standing alone
            self.k += 1
            return self.scalar_or_flow(content, self.rows[self.k - 1][2])
        return self.map(indent)

    def _key(self, content: str) -> Optional[Tuple[str, str]]:
        if content[:1] in ("'", '"'):
            f = _Flow(content, 0)
            try:
                key = f.quoted()
            except YamlError:
                return None
            rest = content[f.i:]
            if rest.startswith(":") and (len(rest) == 1 or rest[1] == " "):
                return key, rest[1:].strip()
            return None
        if content[:1] in ("[", "{"):
            return None
        m = re.match(r"^([^:#]+?|[^:#]*:[^ ][^:]*?):(?: (.*)|$)", content)
        if not m:
            return None
        return m.group(1).strip(), (m.group(2) or "").strip()

    def map(self, indent: int) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        while self.k < len(self.rows):
            ind, content, line = self.rows[self.k]
            if ind < indent:
                break
            if ind > indent:
                raise YamlError(f"line {line}: unexpected indentation")
            kv = self._key(content)
            if kv is None:
                raise YamlError(f"line {line}: a «key: value» was expected")
            key, rest = kv
            self.k += 1
            out[key] = self.after_key(rest, indent, line)
        return out

    def after_key(self, rest: str, indent: int, line: int) -> Any:
        if rest in ("|", ">", "|-", ">-", "|+", ">+"):
            return self.block_scalar(rest, indent)
        if rest:
            return self.scalar_or_flow(rest, line)
        if self.k < len(self.rows):
            nind, ncontent, _ = self.rows[self.k]
            if nind > indent:
                return self.block(nind)
            # «key:» followed by a sequence at the same indentation
            if nind == indent and (ncontent.startswith("- ") or ncontent == "-"):
                return self.seq(indent)
        return None

    def seq(self, indent: int) -> List[Any]:
        out: List[Any] = []
        while self.k < len(self.rows):
            ind, content, line = self.rows[self.k]
            if ind != indent or not (content.startswith("- ") or content == "-"):
                if ind > indent:
                    raise YamlError(f"line {line}: unexpected indentation")
                break
            item = content[1:].strip()
            self.k += 1
            if not item:
                if self.k < len(self.rows) and self.rows[self.k][0] > indent:
                    out.append(self.block(self.rows[self.k][0]))
                else:
                    out.append(None)
                continue
            kv = self._key(item) if item[:1] not in ("[", "{") else None
            if kv is not None:
                # «- key: value» opens a mapping whose other keys sit under it
                sub_indent = indent + 2 + (len(content[1:]) - len(content[1:].lstrip(" ")) - 1)
                key, rest = kv
                m: Dict[str, Any] = {key: self.after_key(rest, sub_indent, line)}
                if self.k < len(self.rows) and self.rows[self.k][0] == sub_indent and self._key(self.rows[self.k][1]):
                    m.update(self.map(sub_indent))
                out.append(m)
            else:
                out.append(self.scalar_or_flow(item, line))
        return out

    def scalar_or_flow(self, text: str, line: int) -> Any:
        if text[:1] in ("[", "{", "'", '"'):
            # a flow collection may go on over the next lines
            while not _balanced(text) and self.k < len(self.rows):
                text += "\n" + self.rows[self.k][1]
                self.k += 1
            f = _Flow(text, line)
            v = f.value(",]}")
            f.ws()
            if f.i < len(f.s):
                raise YamlError(f"line {line}: something after a closed value: «{f.s[f.i:f.i + 20]}»")
            return v
        return _plain(text)

    def block_scalar(self, style: str, indent: int) -> str:
        # the raw lines under the key, as written (comments are text here)
        start_line = self.rows[self.k - 1][2]
        lines: List[str] = []
        n = start_line
        block_ind = None
        while n < len(self.raw):
            ln = self.raw[n]
            if ln.strip() == "":
                lines.append("")
                n += 1
                continue
            li = len(ln) - len(ln.lstrip(" "))
            if li <= indent:
                break
            if block_ind is None:
                block_ind = li
            lines.append(ln[block_ind:])
            n += 1
        while self.k < len(self.rows) and self.rows[self.k][2] <= n:
            self.k += 1
        while lines and lines[-1] == "":
            lines.pop()
        if style.startswith(">"):
            text = re.sub(r"(?<!\n)\n(?!\n)", " ", "\n".join(lines))
        else:
            text = "\n".join(lines)
        return text if style.endswith("-") else text + "\n"


# ── the package ──────────────────────────────────────────────────────────────

class PackageError(ValueError):
    pass


class ShaMismatch(PackageError):
    """MICRO-PT95 · the download is not the package the catalogue names."""

    def __init__(self, msg: str, got: str, want: str):
        super().__init__(msg)
        self.got, self.want = got, want


def _text(z: zipfile.ZipFile, name: str) -> str:
    return z.read(name).decode("utf-8-sig")


def _yaml_or_json(z: zipfile.ZipFile, base: str) -> Tuple[Optional[str], Any]:
    for ext in (".yaml", ".yml", ".json"):
        n = base + ext
        if n in z.namelist():
            t = _text(z, n)
            try:
                return n, (json.loads(t) if ext == ".json" else load_yaml(t))
            except (YamlError, ValueError) as exc:
                raise PackageError(f"{n}: {exc}") from exc
    return None, None


def _lang_text(v: Any) -> bool:
    return isinstance(v, str) or (isinstance(v, dict) and any(isinstance(v.get(k), str) for k in ("it", "en")))


def lesson_problems(lesson: Dict[str, Any], where: str) -> List[str]:
    """What makes a lesson unreadable by the engine: a step kind or a
    condition it does not know, a step with nothing to check."""
    out: List[str] = []
    passi = lesson.get("passi")
    if not isinstance(passi, list) or not passi:
        return [f"{where}: no «passi»"]
    for i, p in enumerate(passi, 1):
        if not isinstance(p, dict):
            out.append(f"{where}, step {i}: not a mapping")
            continue
        if p.get("tipo") not in STEP_KINDS:
            out.append(f"{where}, step {i}: tipo «{p.get('tipo')}» is not one of {', '.join(STEP_KINDS)}")
        if not _lang_text(p.get("testo")):
            out.append(f"{where}, step {i}: no «testo»")
        ver = p.get("verifica")
        if not isinstance(ver, list) or not ver:
            out.append(f"{where}, step {i}: no «verifica»")
            continue
        for c in ver:
            kind = next(iter(c), None) if isinstance(c, dict) and len(c) == 1 else None
            if kind not in CONDITIONS:
                out.append(f"{where}, step {i}: condition {json.dumps(c, ensure_ascii=False)} is not one of {', '.join(CONDITIONS)}")
    return out


def read_package(data: bytes) -> Dict[str, Any]:
    """The ``.emtraining`` zip as the page wants it. Raises PackageError."""
    if len(data) > MAX_PACKAGE:
        raise PackageError("over 64 MB: not a training package")
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise PackageError("not a zip (.emtraining is a zip)") from exc
    names = [n for n in z.namelist() if not n.endswith("/") and "__MACOSX" not in n]
    # a package zipped with its folder: one common top folder is stripped
    root = ""
    if names and "percorso.yaml" not in names and "percorso.yml" not in names and "percorso.json" not in names:
        tops = {n.split("/", 1)[0] for n in names if "/" in n}
        if len(tops) == 1:
            root = tops.pop() + "/"
    for n in names:
        if n.startswith("/") or ".." in n.split("/"):
            raise PackageError(f"a name that leaves the package: {n}")
    pname, percorso = _yaml_or_json(z, root + "percorso")
    if not isinstance(percorso, dict):
        raise PackageError("no percorso.yaml in the package")
    _, manifest = _yaml_or_json(z, root + "manifest")
    manifest = manifest if isinstance(manifest, dict) else {}
    # MICRO-PT95 · format 2: the facts of «rappresenta» and «domanda» as
    # fingerprints, salted by the manifest's «sale»
    fmt = manifest.get("versione_formato", 1)
    if not isinstance(fmt, int) or fmt not in FORMATS:
        raise PackageError(f"a package of format {fmt}: this EMStudio reads the formats {', '.join(map(str, FORMATS))} — update EMStudio")
    if fmt == FORMAT_SEALED and not str(manifest.get("sale") or "").strip():
        raise PackageError("a package of format 2 without its «sale» in manifest.json")
    ids = percorso.get("lezioni")
    if not isinstance(ids, list) or not ids:
        raise PackageError(f"{pname}: no «lezioni»")
    problems: List[str] = []
    lessons: List[Dict[str, Any]] = []
    for lid in ids:
        lid = str(lid)
        base = next((b for b in (f"{root}lezioni/{lid}/", f"{root}{lid}/") if any(n.startswith(b) for n in names)), None)
        if base is None:
            problems.append(f"lesson {lid}: no folder lezioni/{lid}/")
            continue
        lname, lesson = _yaml_or_json(z, base + "lezione")
        if not isinstance(lesson, dict):
            problems.append(f"lesson {lid}: no lezione.yaml")
            continue
        problems += lesson_problems(lesson, lname or lid)
        start = None
        if base + "partenza.em.json" in names:
            try:
                start = json.loads(_text(z, base + "partenza.em.json"))
            except ValueError as exc:
                problems.append(f"lesson {lid}: partenza.em.json is not JSON ({exc})")
        images: Dict[str, str] = {}
        for n in names:
            if not n.startswith(base + "immagini/"):
                continue
            ext = posixpath.splitext(n)[1].lower()
            if ext not in IMAGE_EXT:
                continue
            info = z.getinfo(n)
            if info.file_size > MAX_IMAGE:
                problems.append(f"lesson {lid}: {n[len(base):]} over 12 MB, left out")
                continue
            mime = mimetypes.guess_type(n)[0] or ("image/svg+xml" if ext == ".svg" else "application/octet-stream")
            images[n[len(base):]] = f"data:{mime};base64," + base64.b64encode(z.read(n)).decode("ascii")
        lessons.append({"id": lid, "lezione": lesson, "partenza": start, "immagini": images,
                        # format 1 carried the solution (specification §11), never read by
                        # the engine; format 2 does not (MICRO-PT95): only said whether there
                        "soluzione": (base + "soluzione.em.json") in names})
    if problems:
        raise PackageError("; ".join(problems))
    return {"ok": True, "manifest": manifest, "percorso": percorso, "lezioni": lessons, "formato": fmt}


def check_sha256(data: bytes, want: Any, url: str = "") -> None:
    """MICRO-PT95 · the catalogue names each package with its sha256: a
    download that is not that package is said, never opened."""
    want = str(want or "").strip().lower()
    if not want:
        return
    got = hashlib.sha256(data).hexdigest()
    if got != want:
        raise ShaMismatch(f"the package downloaded{(' from ' + url) if url else ''} is not the one the catalogue names: "
                           f"sha256 {got[:16]}… instead of {want[:16]}…", got, want)


def fetch_package(url: str, opener=None) -> bytes:
    """The package at an address (a release of the repository, a static page):
    http(s) only, at most 64 MB."""
    import urllib.request
    if not re.match(r"^https?://", url or "", re.I):
        raise PackageError("an address http:// or https:// is wanted")
    req = urllib.request.Request(url, headers={"User-Agent": "EMStudio-training"})
    if opener is None:
        # MICRO-PT110 · Python's own: the bridge hands its em_net.urlopen
        # (its certificates) through ``answer(fetch=…)``; nothing of the bridge here
        opener = urllib.request.urlopen
    with opener(req, timeout=60) as res:
        data = res.read(MAX_PACKAGE + 1)
    if len(data) > MAX_PACKAGE:
        raise PackageError("over 64 MB: not a training package")
    return data


# ── the seven conditions, asked of s3Dgraphy ─────────────────────────────────

def _graph_of(doc: Dict[str, Any]):
    from s3dgraphy import api
    graph, _warnings = api.load_emjson(doc)
    return graph


def _live(graph):
    from s3dgraphy.dissemination import is_removed_edge, is_removed_node
    nodes = [n for n in graph.nodes if not is_removed_node(n)]
    ids = {n.node_id for n in nodes}
    edges = [e for e in graph.edges if not is_removed_edge(e)
             and e.edge_source in ids and e.edge_target in ids]
    return nodes, edges


def _name(n) -> str:
    return str(getattr(n, "name", "") or "").strip()


def edge_reading(et: str, dm=None) -> Tuple[str, bool, bool]:
    """An edge type in s3Dgraphy's CANONICAL reading: ``(name, ends swapped?,
    symmetric?)``. ``is_before`` is ``is_after`` with the ends swapped; a
    symmetric edge (``has_same_time``) holds both ways. The ONE reading of an
    edge used by the checks below and by the fingerprints of format 2 (the
    packer in em-academy calls this same function, MICRO-PT95)."""
    if dm is None:
        from s3dgraphy.edges.connections_loader import get_connections_datamodel
        dm = get_connections_datamodel()
    name = dm.normalize_edge_name(et, prefer_canonical=False) or et
    if dm.edge_exists(name):
        if dm.is_symmetric(dm.normalize_edge_name(name) or name):
            return dm.normalize_edge_name(name) or name, False, True
        if not dm.is_canonical(name):
            return dm.normalize_edge_name(name) or name, True, False
    return name, False, False


def implied_reading(et: str, dm=None) -> Optional[Tuple[str, bool, bool]]:
    """The TEMPORAL relation an edge type implies, as the connections datamodel
    declares it (``implies: {edge, source_is_more_recent}``): ``(name, ends
    swapped?, symmetric?)`` in the canonical reading of the implied relation,
    or None when the edge implies nothing or is that relation itself.

    MICRO-PT105 (E.D., 23 Dec 2026, L03 step 2): «Wall SU102 abuts SU100»
    drawn with Abuts is right — abuts implies is_after (the source is more
    recent), so a condition on is_after holds with it; cuts, fills and
    overlies too; bonded_to and equals imply has_same_time. The rule is the
    datamodel's, read here, never a list written in this file; the facts of
    the published packages do not change (the reading only ADDS the implied
    relation on the student's side)."""
    if dm is None:
        from s3dgraphy.edges.connections_loader import get_connections_datamodel
        dm = get_connections_datamodel()
    name = dm.normalize_edge_name(et, prefer_canonical=False) or et
    d = dm.get_edge_definition(name) or {}
    imp = d.get("implies") or {}
    target = imp.get("edge")
    if not target:
        return None
    own, _s, _y = edge_reading(name, dm)
    tname, tswap, tsym = edge_reading(str(target), dm)
    if tname == own:
        return None
    if tsym:
        return tname, False, True
    swapped = not bool(imp.get("source_is_more_recent", True))
    return tname, swapped != tswap, False


class _Reading:
    """The graph read once for a batch of conditions."""

    def __init__(self, graph):
        from s3dgraphy.edges.connections_loader import get_connections_datamodel
        self.graph = graph
        self.dm = get_connections_datamodel()
        self.nodes, self.edges = _live(graph)
        self.by_id = {n.node_id: n for n in self.nodes}
        self.by_name: Dict[str, List[Any]] = {}
        for n in self.nodes:
            self.by_name.setdefault(_name(n), []).append(n)
        # every edge in its canonical reading: (type, source, target)
        self.canon: List[Tuple[str, str, str]] = []
        for e in self.edges:
            self.canon.append(self.canonical(e.edge_type, e.edge_source, e.edge_target))
        # MICRO-PT105 · the temporal relation each physical one implies
        # (abuts → is_after, bonded_to → has_same_time), in its canonical reading
        self.implied: List[Tuple[str, str, str]] = []
        for e in self.edges:
            imp = implied_reading(e.edge_type, self.dm)
            if imp is None:
                continue
            t, sw, sym = imp
            s, d = (e.edge_target, e.edge_source) if sw else (e.edge_source, e.edge_target)
            self.implied.append((t, s, d))

    def canonical(self, et: str, s: str, t: str) -> Tuple[str, str, str]:
        name, swapped, _sym = edge_reading(et, self.dm)
        return (name, t, s) if swapped else (name, s, t)

    def symmetric(self, et: str) -> bool:
        return self.dm.is_symmetric(self.dm.normalize_edge_name(et) or et)

    def drawn_between(self, A: Iterable[str], B: Iterable[str]) -> List[Dict[str, str]]:
        """MICRO-PT105 · the edges the student's graph holds between the nodes
        ``A`` and the nodes ``B``, as they are DRAWN (their own type and
        direction, names for ends): what the panel says back («You drew: SU102
        — Has same time — SU100»). The student drew them: saying them gives
        nothing away."""
        A, B = set(A), set(B)
        out: List[Dict[str, str]] = []
        for e in self.edges:
            s, d = e.edge_source, e.edge_target
            if (s in A and d in B) or (s in B and d in A):
                item = {"type": str(e.edge_type), "da": _name(self.by_id[s]), "a": _name(self.by_id[d])}
                if item not in out:
                    out.append(item)
        return out

    def drawn_named(self, a: Any, b: Any) -> List[Dict[str, str]]:
        return self.drawn_between({n.node_id for n in self.named(a)}, {n.node_id for n in self.named(b)})

    def named(self, name: Any, types: Optional[Iterable[str]] = None) -> List[Any]:
        got = self.by_name.get(str(name).strip(), [])
        if types:
            want = set(types)
            got = [n for n in got if getattr(n, "node_type", "") in want]
        return got

    def epochs_named(self, name: Any) -> List[str]:
        from s3dgraphy.nodes.epoch_node import EpochNode
        return [n.node_id for n in self.named(name) if isinstance(n, EpochNode)]

    def has_edge(self, et: str, a: Any, b: Any) -> Tuple[bool, Dict[str, Any]]:
        """Is there an edge of type ``et`` from the node named ``a`` to the
        node named ``b``, read canonically? The facts beside the answer say what
        the graph holds between the two instead (the reversed arrow, another
        type) — the engine's «correggi» can be chosen on them."""
        want, ws, wt = self.canonical(et, "A", "B")
        A = {n.node_id for n in self.named(a)}
        B = {n.node_id for n in self.named(b)}
        facts: Dict[str, Any] = {}
        if not A:
            facts["missing"] = [str(a)]
        if not B:
            facts.setdefault("missing", []).append(str(b))
        if not A or not B:
            return False, facts
        # the canonical reading may have swapped the ends (asking is_before)
        src, dst = (A, B) if (ws, wt) == ("A", "B") else (B, A)
        sym = self.symmetric(want)
        ok = False
        between: List[str] = []
        reversed_ = False
        for (t, s, d) in self.canon:
            if (s in src and d in dst) or (sym and s in dst and d in src):
                if t == want:
                    ok = True
                else:
                    between.append(t)
            elif s in dst and d in src:
                if t == want:
                    reversed_ = True
                else:
                    between.append(t)
        # MICRO-PT105 · a relation that IMPLIES the one asked holds it too
        # (Abuts for is_after), in its direction; the other way it is reversed
        for (t, s, d) in self.implied:
            if t != want:
                continue
            if (s in src and d in dst) or (sym and s in dst and d in src):
                ok = True
            elif s in dst and d in src:
                reversed_ = True
        if reversed_:
            facts["reversed"] = True
        drawn = self.drawn_between(A, B)
        if drawn:
            facts["drawn"] = drawn
        if between:
            facts["between"] = sorted(set(between))
        return ok, facts


def _cond_nodo(r: _Reading, arg: Dict[str, Any], _sel) -> Tuple[bool, Dict[str, Any]]:
    name, tipo = arg.get("nome"), arg.get("tipo")
    got = r.named(name)
    if not got:
        return False, {"missing": [str(name)]}
    # MICRO-PT105 · `tipo` may be a list: every type right in Extended Matrix
    # (a destruction is a US, or a negative US-)
    tipi = [str(x) for x in tipo] if isinstance(tipo, list) else ([str(tipo)] if tipo else [])
    if tipi and not any(getattr(n, "node_type", "") in tipi for n in got):
        return False, {"type": sorted({str(getattr(n, "node_type", "")) for n in got})}
    return True, {}


def _cond_arco(r: _Reading, arg, _sel):
    return r.has_edge(str(arg.get("tipo")), arg.get("da"), arg.get("a"))


def _cond_arco_assente(r: _Reading, arg, _sel):
    ok, facts = r.has_edge(str(arg.get("tipo")), arg.get("da"), arg.get("a"))
    facts.pop("missing", None)
    return (not ok), facts


def _units(r: _Reading, name) -> List[Any]:
    from s3dgraphy.nodes.stratigraphic_node import StratigraphicNode
    return [n for n in r.named(name) if isinstance(n, StratigraphicNode)]


def _cond_in_epoca(r: _Reading, arg, _sel):
    from s3dgraphy.unit_life import unit_life
    units = _units(r, arg.get("nodo"))
    if not units:
        return False, {"missing": [str(arg.get("nodo"))]}
    want = set(r.epochs_named(arg.get("epoca")))
    if not want:
        return False, {"missing_epoch": str(arg.get("epoca"))}
    births = []
    for u in units:
        b = unit_life(r.graph, u.node_id)["birth"]
        if b in want:
            return True, {}
        births.append(_name(r.by_id[b]) if b in r.by_id else None)
    return False, {"born_in": [b for b in births if b] or None}


def _cond_vive_in(r: _Reading, arg, _sel):
    from s3dgraphy.unit_life import lives_in
    units = _units(r, arg.get("nodo"))
    if not units:
        return False, {"missing": [str(arg.get("nodo"))]}
    names = arg.get("epoche")
    names = names if isinstance(names, list) else [names]
    missing = []
    for ep in names:
        eids = r.epochs_named(ep)
        if not eids or not any(lives_in(r.graph, u.node_id, e) for u in units for e in eids):
            missing.append(str(ep))
    return (not missing), ({"not_in": missing} if missing else {})


def _cond_catena(r: _Reading, arg, _sel):
    """unit N —has_property→ property X —has_data_provenance→ (combiner
    —combines→)* extractor —extracted_from→ document. Each step an edge read
    canonically; the class of each node is s3Dgraphy's."""
    from s3dgraphy.nodes.combiner_node import CombinerNode
    from s3dgraphy.nodes.document_node import DocumentNode
    from s3dgraphy.nodes.extractor_node import ExtractorNode
    from s3dgraphy.nodes.property_node import PropertyNode
    units = _units(r, arg.get("nodo"))
    if not units:
        return False, {"missing": [str(arg.get("nodo"))]}
    out: Dict[str, List[str]] = {}
    for (t, s, d) in r.canon:
        out.setdefault(s, []).append((t, d))  # type: ignore[arg-type]
    prop_name = str(arg.get("proprieta") or "").strip()
    props = [d for u in units for (t, d) in out.get(u.node_id, []) if t == "has_property"
             and isinstance(r.by_id.get(d), PropertyNode) and _name(r.by_id[d]) == prop_name]
    if not props:
        return False, {"stops_at": "proprieta"}
    want_doc = str(arg.get("documento") or "").strip()
    best = "proprieta"
    for p in props:
        seen = set()
        frontier = [d for (t, d) in out.get(p, []) if t == "has_data_provenance"]
        if frontier:
            best = max(best, "estrattore", key=["proprieta", "estrattore", "documento"].index)
        while frontier:
            cur = frontier.pop()
            if cur in seen:
                continue
            seen.add(cur)
            n = r.by_id.get(cur)
            if isinstance(n, CombinerNode):
                frontier += [d for (t, d) in out.get(cur, []) if t == "combines"]
            elif isinstance(n, ExtractorNode):
                docs = [d for (t, d) in out.get(cur, []) if t == "extracted_from"
                        and isinstance(r.by_id.get(d), DocumentNode)]
                if docs:
                    best = "documento"
                    if not want_doc or any(_name(r.by_id[d]) == want_doc for d in docs):
                        return True, {}
    return False, {"stops_at": best}


def _cond_selezione(r: _Reading, arg, selected):
    want = arg if not isinstance(arg, dict) else arg.get("nodo")
    sel = [r.by_id[i] for i in (selected or []) if i in r.by_id]
    names = [_name(n) for n in sel]
    if len(sel) == 1 and names[0] == str(want).strip():
        return True, {}
    return False, {"selected": names}


_CHECKS = {"nodo": _cond_nodo, "arco": _cond_arco, "arco_assente": _cond_arco_assente,
           "in_epoca": _cond_in_epoca, "vive_in": _cond_vive_in, "catena": _cond_catena,
           "selezione": _cond_selezione}


def check(doc: Dict[str, Any], conditions: List[Dict[str, Any]], selected: Optional[List[str]] = None) -> Dict[str, Any]:
    """Each condition ``{kind: arg}`` → ``{kind, ok, facts}`` in order."""
    r = _Reading(_graph_of(doc))
    results = []
    for c in conditions or []:
        if not isinstance(c, dict) or len(c) != 1:
            results.append({"kind": None, "ok": False, "facts": {"error": "not a condition"}})
            continue
        kind, arg = next(iter(c.items()))
        fn = _CHECKS.get(kind)
        if fn is None:
            results.append({"kind": kind, "ok": False, "facts": {"error": f"unknown condition {kind}"}})
            continue
        ok, facts = fn(r, arg if arg is not None else {}, selected)
        results.append({"kind": kind, "ok": bool(ok), "facts": facts})
    return {"ok": True, "results": results, "all": all(x["ok"] for x in results)}


# ── format 2: the facts as fingerprints, the texts sealed (MICRO-PT95) ───────
#
# E.D., 22 Dec 2026: the public package carries no solution. In the steps
# «rappresenta» and «domanda» each condition of `verifica` is a FINGERPRINT of
# its fact (the kind of condition stays readable, the fact does not), and the
# lesson's «bravo» and «correggi» travel SEALED with a key made from the fact
# that makes them appear: the right fact (bravo), the reversed arrow, another
# connector between the same units, the unit in another lane. The salt is in
# the package's manifest. A BRAKE for whoever peeks, NOT a defence: who knows
# the units' names (they are in the step's text) guesses a fact in a moment;
# the real check is the test for the badge, outside EMStudio.
#
# A fact is written in its CANONICAL form before it is fingerprinted, with
# s3Dgraphy's reading of the edges (`edge_reading`): the packer of em-academy
# calls `condition_facts` / `seal_step`, the bridge `graph_facts` /
# `check_sealed`, the same strings on both sides. Standard library only.

FORMAT_SEALED = 2
#: the formats this reader knows
FORMATS = (1, 2)
_SEP = "\x1f"


def _nm(x: Any) -> str:
    return unicodedata.normalize("NFC", str(x if x is not None else "")).strip()


def fact(kind: str, *parts: Any) -> str:
    """A fact as a string: its kind and its parts, names normalised (NFC, no
    blanks at the ends)."""
    return _SEP.join([kind] + [_nm(p) for p in parts])


def fact_edge(et: str, a: Any, b: Any, dm=None) -> Tuple[str, str, str]:
    """(the fact of the edge, the fact of the reversed edge or "", the fact of
    the pair of units) for an edge of type ``et`` from ``a`` to ``b``, read
    canonically."""
    name, swapped, sym = edge_reading(str(et), dm)
    a, b = _nm(a), _nm(b)
    if swapped:
        a, b = b, a
    if sym:
        a, b = sorted((a, b))
    pair = fact("coppia", *sorted((a, b)))
    return fact("arco", name, a, b), ("" if sym else fact("arco", name, b, a)), pair


def condition_facts(cond: Dict[str, Any], dm=None) -> Dict[str, Any]:
    """A condition in clear → ``{kind, facts: [the facts that make it true],
    variants: [(name, fact)]}``. A variant is a wrong act the lesson can speak
    of: the arrow reversed, another connector between the same two units, the
    unit present elsewhere (another lane, another type). For ``arco_assente``
    the fact is the one that must NOT be in the graph."""
    kind, arg = next(iter(cond.items()))
    a = arg if isinstance(arg, dict) else {"nodo": arg}
    if kind == "nodo":
        nome, tipo = a.get("nome"), a.get("tipo")
        if isinstance(tipo, list) and len(tipo) > 1:
            # MICRO-PT105 · one of several types: ANY of them holds it.
            # MICRO-PT108 · in a form the engine of PT95 (EMStudio dev.217,
            # dev.218) reads too: the condition's own fact is the UNIT with that
            # name (every engine computes it, and it keys the «bravo» whichever
            # type was drawn); the types are an extra list (``una``) only the
            # engines from PT108 on ask — the older ones skip it, so they take a
            # stratigraphic unit of any type there, and never refuse a right one
            return {"kind": kind, "facts": [fact("unita", nome)], "any": [fact("nodo", t, nome) for t in tipo],
                    "variants": [("present", fact("nome", nome))]}
        if isinstance(tipo, list):
            tipo = tipo[0] if tipo else None
        if tipo:
            return {"kind": kind, "facts": [fact("nodo", tipo, nome)], "variants": [("present", fact("nome", nome))]}
        return {"kind": kind, "facts": [fact("nome", nome)], "variants": []}
    if kind in ("arco", "arco_assente"):
        f, rev, pair = fact_edge(str(a.get("tipo")), a.get("da"), a.get("a"), dm)
        if kind == "arco_assente":
            return {"kind": kind, "facts": [f], "variants": []}
        return {"kind": kind, "facts": [f], "variants": ([("reversed", rev)] if rev else []) + [("between", pair)]}
    if kind == "in_epoca":
        return {"kind": kind, "facts": [fact("in_epoca", a.get("nodo"), a.get("epoca"))],
                "variants": [("elsewhere", fact("unita", a.get("nodo")))]}
    if kind == "vive_in":
        eps = a.get("epoche")
        eps = eps if isinstance(eps, list) else [eps]
        return {"kind": kind, "facts": [fact("vive_in", a.get("nodo"), e) for e in eps],
                "variants": [("present", fact("unita", a.get("nodo")))]}
    if kind == "catena":
        parts = [a.get("nodo"), a.get("proprieta")] + ([a.get("documento")] if a.get("documento") else [])
        return {"kind": kind, "facts": [fact("catena", *parts)], "variants": [("present", fact("unita", a.get("nodo")))]}
    if kind == "selezione":
        return {"kind": kind, "facts": [fact("selezione", a.get("nodo"))], "variants": []}
    raise ValueError(f"unknown condition {kind}")


def fingerprint(salt: str, f: str) -> str:
    return hashlib.sha256(f"{salt}\x00impronta\x00{f}".encode("utf-8")).hexdigest()[:32]


def _key(salt: str, facts: List[str]) -> bytes:
    return hashlib.sha256((f"{salt}\x00chiave\x00" + "\x1e".join(facts)).encode("utf-8")).digest()


def _stream(key: bytes, nonce: bytes, n: int) -> bytes:
    out = bytearray()
    i = 0
    while len(out) < n:
        out += hashlib.sha256(key + nonce + i.to_bytes(4, "big")).digest()
        i += 1
    return bytes(out[:n])


def seal(salt: str, facts: List[str], obj: Any) -> str:
    """``obj`` (a text {it, en}) sealed under the key of ``facts``:
    base64(nonce 16 · ciphertext · tag 16). Deterministic (the package is
    reproducible): the nonce comes from the key and the text."""
    key = _key(salt, facts)
    data = json.dumps(obj, ensure_ascii=False, sort_keys=True).encode("utf-8")
    nonce = hmac.new(key, b"nonce" + data, hashlib.sha256).digest()[:16]
    ct = bytes(x ^ y for x, y in zip(data, _stream(key, nonce, len(data))))
    tag = hmac.new(key, nonce + ct, hashlib.sha256).digest()[:16]
    return base64.b64encode(nonce + ct + tag).decode("ascii")


def unseal(salt: str, facts: List[str], sealed: Any) -> Any:
    """The text sealed under ``facts``, or None (another key, a broken seal)."""
    try:
        raw = base64.b64decode(str(sealed), validate=True)
    except Exception:
        return None
    if len(raw) < 33:
        return None
    key = _key(salt, facts)
    nonce, ct, tag = raw[:16], raw[16:-16], raw[-16:]
    if not hmac.compare_digest(tag, hmac.new(key, nonce + ct, hashlib.sha256).digest()[:16]):
        return None
    try:
        return json.loads(bytes(x ^ y for x, y in zip(ct, _stream(key, nonce, len(ct)))).decode("utf-8"))
    except ValueError:
        return None


#: the steps whose facts are sealed in format 2 (the «gesto» stays in clear:
#: its sentence already says what to do)
SEALED_KINDS = ("rappresenta", "domanda")


def is_sealed(cond: Any) -> bool:
    if not isinstance(cond, dict) or len(cond) != 1:
        return False
    arg = next(iter(cond.values()))
    return isinstance(arg, dict) and "impronte" in arg


def seal_step(step: Dict[str, Any], salt: str, dm=None) -> Dict[str, Any]:
    """A step «rappresenta» or «domanda» in clear → the same step of format 2:
    every condition a fingerprint, «bravo» and the «correggi» sealed;
    ``correggi.selezione`` (said at every wrong selection) and ``aiuto`` (said
    when something is simply missing) stay in clear — the packer refuses them
    when they say the answer."""
    out: Dict[str, Any] = {k: v for k, v in step.items() if k not in ("verifica", "bravo", "correggi")}
    out["sigillato"] = FORMAT_SEALED
    cor = step.get("correggi") or {}
    positive: List[str] = []
    ver = []
    for c in step.get("verifica") or []:
        cf = condition_facts(c, dm)
        kind = cf["kind"]
        text = cor.get(kind) if kind != "selezione" else None
        arg: Dict[str, Any] = {"impronte": [fingerprint(salt, f) for f in cf["facts"]]}
        if kind == "arco_assente":
            if text:
                arg["testo"] = seal(salt, cf["facts"], text)
        else:
            positive += cf["facts"]
            if cf.get("any"):
                # MICRO-PT108 · the right types, one of which must be there
                arg["una"] = [fingerprint(salt, f) for f in cf["any"]]
            vs = []
            for (vname, vf) in cf["variants"]:
                v: Dict[str, Any] = {"impronta": fingerprint(salt, vf)}
                if text:
                    v["testo"] = seal(salt, [vf], text)
                vs.append(v)
            if vs:
                arg["varianti"] = vs
        ver.append({kind: arg})
    out["verifica"] = ver
    if step.get("bravo"):
        out["bravo_chiuso"] = seal(salt, positive, step["bravo"])
    if cor.get("selezione"):
        out["correggi"] = {"selezione": cor["selezione"]}
    return out


def _chains(r: "_Reading") -> List[Tuple[str, str, Optional[str]]]:
    """(unit, property, document or None) for every paradata chain of the
    graph: unit —has_property→ property —has_data_provenance→ (combiner
    —combines→)* extractor —extracted_from→ document."""
    from s3dgraphy.nodes.combiner_node import CombinerNode
    from s3dgraphy.nodes.document_node import DocumentNode
    from s3dgraphy.nodes.extractor_node import ExtractorNode
    from s3dgraphy.nodes.property_node import PropertyNode
    from s3dgraphy.nodes.stratigraphic_node import StratigraphicNode
    out_e: Dict[str, List[Tuple[str, str]]] = {}
    for (t, s, d) in r.canon:
        out_e.setdefault(s, []).append((t, d))
    res: List[Tuple[str, str, Optional[str]]] = []
    for u in r.nodes:
        if not isinstance(u, StratigraphicNode):
            continue
        for (t, p) in out_e.get(u.node_id, []):
            if t != "has_property" or not isinstance(r.by_id.get(p), PropertyNode):
                continue
            res.append((_name(u), _name(r.by_id[p]), None))
            seen, frontier = set(), [d for (t2, d) in out_e.get(p, []) if t2 == "has_data_provenance"]
            while frontier:
                cur = frontier.pop()
                if cur in seen:
                    continue
                seen.add(cur)
                n = r.by_id.get(cur)
                if isinstance(n, CombinerNode):
                    frontier += [d for (t2, d) in out_e.get(cur, []) if t2 == "combines"]
                elif isinstance(n, ExtractorNode):
                    for (t2, d) in out_e.get(cur, []):
                        if t2 == "extracted_from" and isinstance(r.by_id.get(d), DocumentNode):
                            res.append((_name(u), _name(r.by_id[p]), _name(r.by_id[d])))
    return res


def graph_facts(r: "_Reading", selected: Optional[List[str]] = None) -> List[str]:
    """Every fact of the student's graph, in the canonical form of
    ``condition_facts``: nodes by type and name, units, their birth epoch and
    the epochs they live in (unit_life), each edge read canonically and the
    pair it joins, the paradata chains, the selection (one node)."""
    from s3dgraphy.nodes.epoch_node import EpochNode
    from s3dgraphy.nodes.stratigraphic_node import StratigraphicNode
    from s3dgraphy.unit_life import lives_in, unit_life
    out: List[str] = []
    epochs = [n for n in r.nodes if isinstance(n, EpochNode)]
    for n in r.nodes:
        out += [fact("nodo", getattr(n, "node_type", ""), _name(n)), fact("nome", _name(n))]
        if isinstance(n, StratigraphicNode):
            out.append(fact("unita", _name(n)))
            try:
                b = unit_life(r.graph, n.node_id)["birth"]
            except Exception:
                b = None
            if b in r.by_id:
                out.append(fact("in_epoca", _name(n), _name(r.by_id[b])))
            for e in epochs:
                try:
                    if lives_in(r.graph, n.node_id, e.node_id):
                        out.append(fact("vive_in", _name(n), _name(e)))
                except Exception:
                    pass
    for e in r.edges:
        s, d = r.by_id.get(e.edge_source), r.by_id.get(e.edge_target)
        if s is None or d is None:
            continue
        f, _rev, pair = fact_edge(e.edge_type, _name(s), _name(d), r.dm)
        out += [f, pair]
        # MICRO-PT105 · and the temporal relation it implies (abuts → is_after)
        imp = implied_reading(e.edge_type, r.dm)
        if imp is not None:
            t, sw, sym = imp
            a, b = (_nm(_name(d)), _nm(_name(s))) if sw else (_nm(_name(s)), _nm(_name(d)))
            if sym:
                a, b = sorted((a, b))
            out.append(fact("arco", t, a, b))
    for (u, p, d) in _chains(r):
        out.append(fact("catena", u, p) if d is None else fact("catena", u, p, d))
    sel = [r.by_id[i] for i in (selected or []) if i in r.by_id]
    if len(sel) == 1:
        out.append(fact("selezione", _name(sel[0])))
    return out


def _drawn_of_fact(r: "_Reading", f: str) -> List[Dict[str, str]]:
    """MICRO-PT105 · the edges as drawn between the two units a fact of an
    edge or of a pair names (``arco|type|a|b``, ``coppia|a|b``)."""
    parts = f.split(_SEP)
    if parts[0] not in ("arco", "coppia") or len(parts) < 3:
        return []
    return r.drawn_named(parts[-2], parts[-1])


def check_sealed(doc: Dict[str, Any], conditions: List[Dict[str, Any]], selected: Optional[List[str]],
                 salt: str, bravo: Optional[str] = None) -> Dict[str, Any]:
    """The conditions of a sealed step asked of the student's graph: the
    graph's facts fingerprinted with the package's salt and compared. Each
    result ``{kind, ok, facts, text?}``: ``facts`` says ``variant`` (a wrong
    act: reversed, between, elsewhere, present), ``present`` (an arco_assente
    that is there), ``wrong`` (another selection) or ``missing``; ``text`` is
    the lesson's «correggi» opened by the fact that made it appear. When every
    condition holds, ``bravo`` is the lesson's, opened by the right facts."""
    r = _Reading(_graph_of(doc))
    have: Dict[str, str] = {}
    for f in graph_facts(r, selected):
        have.setdefault(fingerprint(salt, f), f)
    results = []
    positive: List[str] = []
    for c in conditions or []:
        if not is_sealed(c):
            results.append({"kind": None, "ok": False, "facts": {"error": "not a sealed condition"}})
            continue
        kind, arg = next(iter(c.items()))
        imps = [str(x) for x in arg.get("impronte") or []]
        res: Dict[str, Any] = {"kind": kind, "ok": False, "facts": {}}
        if kind == "arco_assente":
            hit = next((h for h in imps if h in have), None)
            res["ok"] = hit is None
            if hit is not None:
                res["facts"] = {"present": True}
                drawn = _drawn_of_fact(r, have[hit])
                if drawn:
                    res["facts"]["drawn"] = drawn
                if arg.get("testo"):
                    t = unseal(salt, [have[hit]], arg["testo"])
                    if t is not None:
                        res["text"] = t
        else:
            ok = bool(imps) and all(h in have for h in imps)
            una = arg.get("una")
            if ok and isinstance(una, list):
                # MICRO-PT105/PT108 · the unit is there: of one of the right types?
                ok = any(str(u) in have for u in una)
            if ok:
                positive += [have[h] for h in imps]
            res["ok"] = ok
            if not ok:
                v = next((v for v in arg.get("varianti") or [] if str(v.get("impronta")) in have), None)
                if v is not None:
                    vf = have[str(v["impronta"])]
                    res["facts"] = {"variant": vf.split(_SEP, 1)[0]}
                    drawn = _drawn_of_fact(r, vf)
                    if drawn:
                        res["facts"]["drawn"] = drawn
                    if v.get("testo"):
                        t = unseal(salt, [vf], v["testo"])
                        if t is not None:
                            res["text"] = t
                elif kind == "selezione" and selected:
                    res["facts"] = {"wrong": True}
                else:
                    res["facts"] = {"missing": True}
        results.append(res)
    allok = bool(results) and all(x["ok"] for x in results)
    out: Dict[str, Any] = {"ok": True, "results": results, "all": allok}
    if allok and bravo:
        b = unseal(salt, positive, bravo)
        if b is not None:
            out["bravo"] = b
    return out


# ── the routes ───────────────────────────────────────────────────────────────

def entry_of(catalogue: Any, pid: str) -> Optional[Dict[str, Any]]:
    """MICRO-PT110 · a path of a catalogue (``{paths: [{id, url, sha256…}]}``,
    em-training's ``catalogo.json`` or the node's ``/v1/training/catalog``) by its id."""
    paths = catalogue.get("paths") if isinstance(catalogue, dict) else None
    for p in paths if isinstance(paths, list) else []:
        if isinstance(p, dict) and str(p.get("id") or "") == pid:
            return p
    return None


class NotServed(PackageError):
    """MICRO-PT110 · an open this house does not do: an address on a node (it
    opens only its own store's packages), an id it does not know."""

    def __init__(self, msg: str, code: str, status: int):
        super().__init__(msg)
        self.code, self.status = code, status


_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}$")


def _open_body(raw: bytes, fetch, resolve) -> bytes:
    if raw[:2] == b"PK":
        return raw
    body = json.loads(raw.decode("utf-8") or "{}")
    if not isinstance(body, dict):
        raise PackageError("the body of /training/open is a package (zip) or {id} or {url, sha256}")
    pid = str(body.get("id") or "").strip()
    if pid:
        if not _ID.match(pid):
            raise NotServed(f"«{pid[:40]}» is not the id of a path", "unknown_id", 404)
        if resolve is None:
            raise NotServed("this house does not open a path by its id", "id_not_served", 404)
        got = resolve(pid)
        if got is None:
            raise NotServed(f"no path «{pid}» here", "unknown_id", 404)
        data, want = got
        # the sha256 the page knows (its catalogue's) and the store's: both checked
        check_sha256(data, want, pid)
        check_sha256(data, body.get("sha256"), pid)
        return data
    url = str(body.get("url") or "")
    if fetch is None:
        raise NotServed("this node opens only the paths of its own store: ask by {id}", "url_not_served", 403)
    data = fetch(url)
    check_sha256(data, body.get("sha256"), url)   # MICRO-PT95
    return data


def answer(path: str, raw: bytes, fetch=None, resolve=None) -> Tuple[int, Dict[str, Any]]:
    """MICRO-PT110 · THE CONTRACT, for the bridge and the node alike.

    ``POST …/training/open``: the body is the package's bytes (a zip), or JSON
    ``{id, sha256?}`` (a path of this house's catalogue: ``resolve(id)`` gives
    ``(bytes, sha256)`` or None), or ``{url, sha256?}`` (only where ``fetch(url)
    → bytes`` is given: the bridge; a node answers 403 ``url_not_served``).
    ``POST …/training/check``: ``{doc, conditions, selected}``, and for a
    sealed step of format 2 also ``{sale, bravo}`` (MICRO-PT95). The answers
    carry ``engine`` (:data:`ENGINE_VERSION`). Errors: 422 (not a package,
    ``code: sha256_mismatch``), 403/404 (``code``: ``url_not_served``,
    ``id_not_served``, ``unknown_id``), 400 (anything else, said)."""
    try:
        if path.endswith("/training/open"):
            out = read_package(_open_body(raw, fetch, resolve))
        elif path.endswith("/training/check"):
            body = json.loads(raw.decode("utf-8") or "{}")
            conds = body.get("conditions") or []
            if body.get("sale") and conds and all(is_sealed(c) for c in conds):
                # MICRO-PT95 · a step of format 2: fingerprints and sealed texts
                out = check_sealed(body.get("doc") or {}, conds, body.get("selected") or [],
                                   str(body["sale"]), body.get("bravo"))
            else:
                out = check(body.get("doc") or {}, conds, body.get("selected") or [])
        else:
            return 404, {"ok": False, "error": "unknown training route", "engine": ENGINE_VERSION}
        out["engine"] = ENGINE_VERSION
        return 200, out
    except ShaMismatch as exc:
        return 422, {"ok": False, "error": str(exc), "code": "sha256_mismatch", "got": exc.got, "want": exc.want, "engine": ENGINE_VERSION}
    except NotServed as exc:
        return exc.status, {"ok": False, "error": str(exc), "code": exc.code, "engine": ENGINE_VERSION}
    except PackageError as exc:
        return 422, {"ok": False, "error": str(exc), "engine": ENGINE_VERSION}
    except Exception as exc:  # pragma: no cover — said to the page, not swallowed
        return 400, {"ok": False, "error": f"{type(exc).__name__}: {exc}", "engine": ENGINE_VERSION}


def route(handler, path: str, raw: bytes, fetch=None, resolve=None) -> None:
    """The bridge's way in (``handler._json``): :func:`answer`, as it is."""
    status, out = answer(path, raw, fetch=fetch, resolve=resolve)
    handler._json(out, status)


if __name__ == "__main__":  # pragma: no cover
    import sys
    if sys.argv[1:] == ["--version"]:
        print(ENGINE_VERSION)
    else:
        print("em_training.py — the engine of EMStudio's training (MICRO-PT61/PT95/PT110); --version")
