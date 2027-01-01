"""I riscontri sull'AI: un pollice in su o in giù, e un commento se c'è
(E.D., 29 dic 2026; MICRO del 1 gen 2027).

Quando StratiField trascrive un comando e propone l'azione che ha capito, la
persona dice se ha funzionato, sia quando ha funzionato sia quando no. Non solo
la voce: **ogni meccanismo in cui c'è l'AI** e in cui una persona vede un
risultato su cui può dire «giusto» o «sbagliato». Questo modulo è il posto
unico in cui quei riscontri stanno sul nodo.

## Un posto solo, che assorbe i riscontri del frasario

I riscontri del frasario (`phrasebook_feedback.py`, 15 dic 2026) erano il primo
caso: «questa frase ha funzionato?». Adesso sono il meccanismo
`voice.understand` di questo archivio, con il riferimento alla frase. La rotta
`POST /v1/phrasebook/feedback` resta com'era per chi la chiama, e scrive qui;
le righe vecchie di `feedback.jsonl` si leggono una volta e si importano,
pseudonime (`_import_legacy`). Il file vecchio non si tocca: porta gli ORCID, e
cancellarlo lo decide chi gestisce il nodo, non un import.

## Pseudonimi, con la regola dell'archivio audio

Nessun ORCID, nessun nome: `speaker` è lo stesso HMAC dell'iD con lo stesso
segreto di `voice_archive.speaker_of`. Lo stesso parlante nei due archivi,
apposta: un riscontro su una trascrizione si lega al suo audio, e chi ha solo
l'esportazione non risale alla persona. **Pseudonimi, non anonimi**: il nodo,
che ha il segreto, ricollega — è per questo che la cancellazione su richiesta
si sa fare (`forget`). E il commento è testo libero: può contenere qualunque
cosa la persona ci scriva, ed è detto dove si scrive.

## Fuori dal grafo

Un riscontro dice come ha funzionato uno strumento, non che cosa c'è in una
US: lo stesso ragionamento dell'archivio audio e dei riscontri del frasario.
Sta nel registro del nodo (`ai-feedback.json`, accanto a `voice-archive.json`),
mai in una stanza. La stanza si scrive nel riscontro, per leggere per scavo;
**non esce** nelle esportazioni, come non entra nell'archivio audio: una
stanza più un'ora spesso dicono chi c'era.

## Il riferimento, e quello che il nodo verifica

Ogni riscontro nomina l'oggetto giudicato (`ref`): l'audio archiviato
(`archive`, `va-…`), la registrazione di una stanza (`recording`,
`sha256:…`) e la versione della trascrizione, le proposte (`proposals`), la
chiamata al modello (`call`, la ricevuta di `/v1/ask`), la frase (`phrase`),
un file prodotto (`asset`). Come la provenienza di un'operazione
(`mcp._source_or_refuse`): severi sulla forma, aperti sul contenuto — una
chiamata che il nodo non ricorda si tiene e si MARCA (`checks.call_known:
false`), perché rifiutare il riscontro di una persona vera lo perderebbe. Quando
la ricevuta c'è, il modello e il ruolo sono quelli della ricevuta, non la
parola del client.
"""

from __future__ import annotations

import csv
import datetime as _dt
import io
import json
import os
import pathlib
import re
import secrets
import threading
from typing import Any, Dict, Iterable, List, Optional, Tuple

#: I MECCANISMI, CHIUSI E CORTI, come i ruoli dei modelli: un settimo è una
#: decisione, non un refuso. Il censimento del 1 gen 2027 (il referto) dice
#: che cosa si giudica in ciascuno e a che cosa si lega.
MECHANISMS: Tuple[str, ...] = (
    "voice.transcription",   # quello che il motore ha sentito
    "voice.understand",      # l'azione che il nodo (o StratiField) ha capito
    "ask",                   # una risposta di POST /v1/ask, qualunque ruolo
    "assistant.proposal",    # una proposta di un assistente via MCP
    "extraction",            # un'estrazione (StratiMiner) depositata con la sua ricevuta
    "image.reading",         # una descrizione di un'immagine fatta da un modello
)

#: che cosa si giudica, per chi legge la carta e per la console
MECHANISM_WORDS: Dict[str, Tuple[str, str]] = {
    "voice.transcription": ("trascrizione della voce", "voice transcription"),
    "voice.understand": ("comando capito", "command understood"),
    "ask": ("risposta di un modello", "a model's answer"),
    "assistant.proposal": ("proposta di un assistente", "an assistant's proposal"),
    "extraction": ("estrazione", "extraction"),
    "image.reading": ("lettura di un'immagine", "image reading"),
}

VERDICTS = ("up", "down")
_VERDICT_WORDS = {"up": "up", "down": "down", "+1": "up", "-1": "down",
                  "1": "up", "-": "down", "+": "up", "su": "up", "giu": "down",
                  "giù": "down", "yes": "up", "no": "down", "true": "up",
                  "false": "down", "👍": "up", "👎": "down"}

#: le chiavi del riferimento, e la forma che ciascuna deve avere
REF_KEYS = ("archive", "recording", "transcript_version", "proposals", "call",
            "phrase", "asset", "path", "text")

#: le chiavi che nominano un OGGETTO del nodo: fanno l'identità di un riscontro
OBJECT_KEYS = ("archive", "recording", "transcript_version", "proposals", "call",
               "asset")

#: un commento è una frase, o qualche frase: non un documento
COMMENT_MAX = 2000
#: quanto si tiene di testo detto (`said`): una frase detta a un microfono
SAID_MAX = 1000
#: oltre questo numero il nodo non ne prende più e lo dice (507): un client in
#: un ciclo non riempie il registro
MAX_RECORDS = int(os.environ.get("EM_AI_FEEDBACK_MAX") or 200_000)

UTC = _dt.timezone.utc
_lock = threading.Lock()
_MEMORY: Dict[str, Any] = {}

_ID = re.compile(r"^fb-\d{8}T\d{6}Z-[0-9a-f]{12}$")
_DIGEST = re.compile(r"^(sha256:)?([0-9a-f]{64})$")
_ARCHIVE_ID = re.compile(r"^va-\d{8}T\d{6}Z-[0-9a-f]{12}$")


class Refused(ValueError):
    """Un riscontro che non si scrive, con la frase per chi l'ha mandato e lo
    stato HTTP che gli spetta."""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


# ══════════════════════════════════════════════════════════════════════════════
# IL REGISTRO — accanto ai consensi della voce, mai nel bucket né in una stanza
# ══════════════════════════════════════════════════════════════════════════════

def _iso(moment: _dt.datetime) -> str:
    return moment.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _parse(text: Any) -> Optional[_dt.datetime]:
    raw = str(text or "").strip()
    if not raw:
        return None
    try:
        moment = _dt.datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        try:
            moment = _dt.datetime.combine(_dt.date.fromisoformat(raw), _dt.time())
        except ValueError:
            return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def now() -> _dt.datetime:
    return _dt.datetime.now(UTC)


def _path() -> Optional[pathlib.Path]:
    from . import transfer
    root = transfer._root()
    return (root / "ai-feedback.json") if root is not None else None


def _read() -> Dict[str, Any]:
    path = _path()
    if path is None:
        return json.loads(json.dumps(_MEMORY))
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write(data: Dict[str, Any]) -> None:
    path = _path()
    if path is None:
        _MEMORY.clear()
        _MEMORY.update(json.loads(json.dumps(data)))
        return
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True),
                   encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    tmp.replace(path)


def _loaded() -> Dict[str, Any]:
    """Il registro, con le righe vecchie del frasario già dentro."""
    raw = _read()
    if _import_legacy(raw):
        _write(raw)
    return raw


# ══════════════════════════════════════════════════════════════════════════════
# L'INTERRUTTORE DEL NODO, e per quali meccanismi
# ══════════════════════════════════════════════════════════════════════════════

def settings() -> Dict[str, Any]:
    """`{enabled, mechanisms, set_by, set_at}`. Accesi di fabbrica, tutti i
    meccanismi: un pollice che non si raccoglie è un pollice che non si mostra,
    e la fase di raccolta è adesso (E.D., 29 dic 2026)."""
    raw = _read().get("settings") or {}
    chosen = raw.get("mechanisms")
    if not isinstance(chosen, list):
        chosen = list(MECHANISMS)
    return {"enabled": bool(raw.get("enabled", True)),
            "mechanisms": [m for m in MECHANISMS if m in chosen],
            "set_by": raw.get("set_by"), "set_at": str(raw.get("set_at") or "")}


def set_settings(*, enabled: Optional[bool] = None,
                 mechanisms: Optional[Iterable[str]] = None,
                 by: Optional[str] = None) -> Dict[str, Any]:
    """ValueError per un meccanismo che non esiste: niente scritto."""
    if mechanisms is not None:
        wanted = [str(m or "").strip() for m in mechanisms]
        unknown = [m for m in wanted if m not in MECHANISMS]
        if unknown:
            raise ValueError(f"the mechanisms are {', '.join(MECHANISMS)} "
                             f"(not {', '.join(unknown)})")
    with _lock:
        raw = _read()
        told = raw.setdefault("settings", {})
        if enabled is not None:
            told["enabled"] = bool(enabled)
        if mechanisms is not None:
            told["mechanisms"] = [m for m in MECHANISMS if m in wanted]
        told["set_by"] = by
        told["set_at"] = _iso(now())
        _write(raw)
    return settings()


def collects(mechanism: str) -> Tuple[bool, str]:
    """→ `(True, "")`, o `(False, perché)`: `node_off`, `mechanism_off`."""
    s = settings()
    if not s["enabled"]:
        return False, "node_off"
    if mechanism not in s["mechanisms"]:
        return False, "mechanism_off"
    return True, ""


# ══════════════════════════════════════════════════════════════════════════════
# LA FORMA DI UN RISCONTRO
# ══════════════════════════════════════════════════════════════════════════════

def verdict_of(value: Any, *, required: bool = True) -> Optional[str]:
    if isinstance(value, bool):
        return "up" if value else "down"
    raw = str(value if value is not None else "").strip().lower()
    if not raw:
        if required:
            raise Refused("a feedback has a verdict: `up` or `down`")
        return None
    if raw not in _VERDICT_WORDS:
        raise Refused(f"`verdict` is `up` or `down`, not {value!r}")
    return _VERDICT_WORDS[raw]


def mechanism_of(value: Any) -> str:
    raw = str(value or "").strip()
    if raw not in MECHANISMS:
        raise Refused(f"`mechanism` is one of {', '.join(MECHANISMS)}"
                      + (f", not {raw!r}" if raw else ": say what is being judged"))
    return raw


def _short(value: Any, limit: int = 200) -> str:
    return str(value if value is not None else "").strip()[:limit]


def ref_of(raw: Any) -> Dict[str, Any]:
    """Il riferimento, controllato nella forma. Vuoto è permesso: un riscontro
    su «la voce oggi» vale, anche se dice meno."""
    if raw in (None, "", {}):
        return {}
    if not isinstance(raw, dict):
        raise Refused("`ref` is an object: archive, recording, proposals, call, "
                      "phrase, asset…")
    unknown = [k for k in raw if k not in REF_KEYS]
    if unknown:
        raise Refused(f"`ref` takes {', '.join(REF_KEYS)} (not {', '.join(unknown)})")
    out: Dict[str, Any] = {}
    archive = _short(raw.get("archive"))
    if archive:
        if not _ARCHIVE_ID.match(archive):
            raise Refused("`ref.archive` is the id of a kept recording, as the "
                          "voice archive gave it: va-YYYYMMDDTHHMMSSZ-<12 hex>")
        out["archive"] = archive
    for key in ("recording", "asset"):
        value = _short(raw.get(key)).lower()
        if value:
            hit = _DIGEST.match(value)
            if not hit:
                raise Refused(f"`ref.{key}` is a digest: 'sha256:<64 hex>'")
            out[key] = f"sha256:{hit.group(2)}"
    proposals = raw.get("proposals")
    if proposals not in (None, "", []):
        if isinstance(proposals, str):
            proposals = [proposals]
        if not isinstance(proposals, list) or len(proposals) > 50:
            raise Refused("`ref.proposals` is a list of proposal ids (at most 50)")
        out["proposals"] = [_short(p, 100) for p in proposals if _short(p, 100)]
    for key in ("call", "phrase", "transcript_version", "path"):
        value = _short(raw.get(key))
        if value:
            out[key] = value
    if out.get("path") and out["path"] not in ("rules", "llm"):
        raise Refused("`ref.path` is `rules` or `llm`, as in a proposal's source")
    text = _short(raw.get("text"), SAID_MAX)
    if text:
        out["text"] = text
    return out


def _key(record: Dict[str, Any]) -> Optional[str]:
    """Che cosa fa di due riscontri lo STESSO riscontro: la stessa persona, lo
    stesso meccanismo, lo stesso oggetto. Il secondo pollice cambia il primo,
    non si somma. Senza persona o senza oggetto, nessuna chiave: si sommano.
    Gli OGGETTI sono quelli che hanno un'identità sul nodo (`OBJECT_KEYS`); la
    frase, la strada e il testo li descrivono: dieci prove della stessa frase
    sono dieci riscontri, non uno."""
    speaker = record.get("speaker")
    ref = record.get("ref") or {}
    if not speaker or not ref:
        return None
    stable = {k: ref[k] for k in OBJECT_KEYS if ref.get(k)}
    if not stable:
        return None
    return json.dumps([speaker, record.get("mechanism"), stable], sort_keys=True)


def _checks(mechanism: str, ref: Dict[str, Any], record: Dict[str, Any]) -> Dict[str, Any]:
    """Quello che il nodo sa verificare, marcato; e dalla ricevuta, il modello
    e il ruolo (la parola del nodo, non quella del client)."""
    out: Dict[str, Any] = {}
    if ref.get("call"):
        receipt = None
        try:
            from . import switchboard
            receipt = switchboard.RECEIPTS.get(ref["call"])
        except Exception:                                   # noqa: BLE001
            receipt = None
        out["call_known"] = receipt is not None
        if receipt:
            record["engine"] = str(receipt.get("model") or record.get("engine") or "")
            record["role"] = str(receipt.get("role") or record.get("role") or "")
            record["sovereign"] = bool(receipt.get("sovereign"))
    if ref.get("archive"):
        try:
            from . import voice_archive
            entry = voice_archive.get(ref["archive"])
        except Exception:                                   # noqa: BLE001
            entry = None
        out["archive_known"] = entry is not None
        if entry and not record.get("engine") and entry.get("engine"):
            record["engine"] = str(entry["engine"])
    if ref.get("phrase"):
        try:
            from . import phrasebook
            out["phrase_known"] = phrasebook.phrase_known(ref["phrase"])
        except Exception:                                   # noqa: BLE001
            out["phrase_known"] = False
    return out


def _phrasebook_version() -> str:
    try:
        from . import phrasebook
        return str(phrasebook.describe().get("version") or "")
    except Exception:                                       # noqa: BLE001
        return ""


# ══════════════════════════════════════════════════════════════════════════════
# SCRIVERE, CAMBIARE, TOGLIERE
# ══════════════════════════════════════════════════════════════════════════════

def give(*, orcid: Optional[str], mechanism: Any, verdict: Any, comment: Any = "",
         ref: Any = None, engine: Any = "", engine_version: Any = "",
         phrasebook_version: Any = "", role: Any = "", tool: Any = "",
         language: Any = "", room: Any = "", client: Any = "",
         verdict_required: bool = True, at: Optional[_dt.datetime] = None,
         check_switch: bool = True) -> Dict[str, Any]:
    """Scrive un riscontro, o cambia quello che la stessa persona aveva già dato
    sullo stesso oggetto. → la scheda, con `replaced`. `Refused` per una forma
    che non regge (400), un interruttore spento (409), un registro pieno (507):
    niente scritto."""
    the_mechanism = mechanism_of(mechanism)
    if check_switch:
        allowed, why = collects(the_mechanism)
        if not allowed:
            raise Refused(
                "this node does not collect feedback at all right now"
                if why == "node_off" else
                f"this node does not collect feedback on {the_mechanism} right now",
                409)
    the_verdict = verdict_of(verdict, required=verdict_required)
    text = str(comment if comment is not None else "").strip()
    if len(text) > COMMENT_MAX:
        raise Refused(f"a comment is at most {COMMENT_MAX} characters "
                      f"(this one is {len(text)})")
    the_ref = ref_of(ref)
    from .voice_archive import speaker_of
    moment = at or now()
    record: Dict[str, Any] = {
        "mechanism": the_mechanism, "verdict": the_verdict, "comment": text,
        "ref": the_ref,
        "engine": _short(engine), "engine_version": _short(engine_version),
        "phrasebook_version": _short(phrasebook_version),
        "role": _short(role), "tool": _short(tool), "language": _short(language, 20),
        "room": _short(room), "client": _short(client),
        "speaker": speaker_of(orcid), "at": _iso(moment), "changed_at": None,
        "pseudonymous": True,
    }
    record["checks"] = _checks(the_mechanism, the_ref, record)
    if the_mechanism.startswith("voice.") and not record["phrasebook_version"]:
        record["phrasebook_version"] = _phrasebook_version()
    key = _key(record)
    with _lock:
        raw = _loaded()
        held: Dict[str, Any] = raw.setdefault("records", {})
        previous = None
        if key:
            previous = next((r for r in held.values() if _key(r) == key), None)
        if previous is not None:
            record["id"] = previous["id"]
            record["at"] = previous["at"]
            record["changed_at"] = _iso(moment)
        else:
            if len(held) >= MAX_RECORDS:
                raise Refused(f"this node holds {len(held)} feedbacks, its ceiling "
                              f"(EM_AI_FEEDBACK_MAX): export and clear before more", 507)
            record["id"] = f"fb-{moment.strftime('%Y%m%dT%H%M%SZ')}-{secrets.token_hex(6)}"
        held[record["id"]] = record
        _write(raw)
    return {**record, "replaced": previous is not None}


def get(feedback_id: str) -> Optional[Dict[str, Any]]:
    if not _ID.match(str(feedback_id or "")):
        return None
    found = (_loaded().get("records") or {}).get(feedback_id)
    return dict(found) if isinstance(found, dict) else None


def _may_touch(record: Dict[str, Any], orcid: Optional[str], operator: bool) -> None:
    if operator:
        return
    from .voice_archive import speaker_of
    mine = speaker_of(orcid)
    if not mine or record.get("speaker") != mine:
        raise PermissionError("only who gave this feedback, or somebody who looks "
                              "after the node, changes or removes it")


def change(feedback_id: str, orcid: Optional[str], *, verdict: Any = None,
           comment: Any = None, operator: bool = False) -> Optional[Dict[str, Any]]:
    """Cambia il verdetto o il commento. None se non c'è; PermissionError se non
    è suo; Refused per una forma che non regge."""
    with _lock:
        raw = _loaded()
        record = (raw.get("records") or {}).get(feedback_id)
        if not isinstance(record, dict):
            return None
        _may_touch(record, orcid, operator)
        if verdict is not None:
            record["verdict"] = verdict_of(verdict)
        if comment is not None:
            text = str(comment).strip()
            if len(text) > COMMENT_MAX:
                raise Refused(f"a comment is at most {COMMENT_MAX} characters")
            record["comment"] = text
        record["changed_at"] = _iso(now())
        _write(raw)
        return dict(record)


def remove(feedback_id: str, orcid: Optional[str], *, operator: bool = False) -> bool:
    with _lock:
        raw = _loaded()
        held = raw.get("records") or {}
        record = held.get(feedback_id)
        if not isinstance(record, dict):
            return False
        _may_touch(record, orcid, operator)
        del held[feedback_id]
        _write(raw)
    return True


def forget(orcid: str) -> List[str]:
    """La cancellazione su richiesta: tutti i riscontri di questa persona,
    trovati col suo parlante. → gli id tolti."""
    from .voice_archive import speaker_of
    who = speaker_of(orcid)
    if not who:
        return []
    with _lock:
        raw = _loaded()
        held = raw.get("records") or {}
        gone = sorted(fid for fid, r in held.items()
                      if isinstance(r, dict) and r.get("speaker") == who)
        for fid in gone:
            del held[fid]
        if gone:
            _write(raw)
    return gone


# ══════════════════════════════════════════════════════════════════════════════
# LEGGERE
# ══════════════════════════════════════════════════════════════════════════════

def entries() -> List[Dict[str, Any]]:
    """Tutti, i più recenti prima."""
    held = _loaded().get("records") or {}
    out = [dict(r) for r in held.values() if isinstance(r, dict)]
    out.sort(key=lambda r: (str(r.get("changed_at") or r.get("at") or ""),
                            str(r.get("id"))), reverse=True)
    return out


def select(*, mechanism: str = "", verdict: str = "", speaker: str = "",
           room: str = "", engine: str = "", since: str = "", until: str = "",
           phrase: str = "", with_comment: bool = False) -> List[Dict[str, Any]]:
    the_mechanism = mechanism_of(mechanism) if mechanism else ""
    the_verdict = verdict_of(verdict) if verdict else ""
    start, end = _parse(since), _parse(until)
    found = []
    for record in entries():
        if the_mechanism and record.get("mechanism") != the_mechanism:
            continue
        if the_verdict and record.get("verdict") != the_verdict:
            continue
        if speaker and record.get("speaker") != speaker:
            continue
        if room and record.get("room") != room:
            continue
        if engine and record.get("engine") != engine:
            continue
        if phrase:
            held = str((record.get("ref") or {}).get("phrase") or "")
            if held != phrase and held.split(":", 1)[0] != phrase:
                continue
        if with_comment and not record.get("comment"):
            continue
        moment = _parse(record.get("at"))
        if start and (moment is None or moment < start):
            continue
        if end and (moment is None or moment > end):
            continue
        found.append(record)
    return found


def mine(orcid: Optional[str]) -> List[Dict[str, Any]]:
    from .voice_archive import speaker_of
    who = speaker_of(orcid)
    return select(speaker=who) if who else []


def count(mechanism: str = "") -> int:
    try:
        return len(select(mechanism=mechanism))
    except (OSError, ValueError):
        return 0


def summary(*, mechanism: str = "", since: str = "", until: str = "",
            room: str = "", last: int = 20) -> Dict[str, Any]:
    """Il quadro: per meccanismo quanti su e quanti giù, per versione (motore,
    versione del motore, frasario) lo stesso con la prima e l'ultima data — è
    l'andamento: una versione nuova che fa più giù si vede — e gli ultimi
    commenti."""
    held = select(mechanism=mechanism, since=since, until=until, room=room)
    by_mechanism: Dict[str, Dict[str, Any]] = {}
    by_version: Dict[Tuple[str, str, str, str], Dict[str, Any]] = {}
    for m in ([mechanism] if mechanism else MECHANISMS):
        by_mechanism[m] = {"mechanism": m, "up": 0, "down": 0, "unsaid": 0,
                           "comments": 0, "total": 0}
    for record in held:
        m = str(record.get("mechanism") or "")
        row = by_mechanism.setdefault(m, {"mechanism": m, "up": 0, "down": 0,
                                          "unsaid": 0, "comments": 0, "total": 0})
        side = record.get("verdict") if record.get("verdict") in VERDICTS else "unsaid"
        row[side] += 1
        row["total"] += 1
        if record.get("comment"):
            row["comments"] += 1
        vkey = (m, str(record.get("engine") or ""),
                str(record.get("engine_version") or ""),
                str(record.get("phrasebook_version") or ""))
        v = by_version.setdefault(vkey, {
            "mechanism": vkey[0], "engine": vkey[1], "engine_version": vkey[2],
            "phrasebook_version": vkey[3], "up": 0, "down": 0, "unsaid": 0,
            "total": 0, "first": "", "last": ""})
        v[side] += 1
        v["total"] += 1
        when = str(record.get("at") or "")
        if when and (not v["first"] or when < v["first"]):
            v["first"] = when
        if when and when > v["last"]:
            v["last"] = when
    for row in list(by_mechanism.values()) + list(by_version.values()):
        said = row["up"] + row["down"]
        row["up_share"] = round(row["up"] / said, 3) if said else None
    versions = sorted(by_version.values(),
                      key=lambda r: (r["mechanism"], r["first"], r["engine"]))
    comments = [{k: r.get(k) for k in ("id", "mechanism", "verdict", "comment",
                                       "engine", "engine_version",
                                       "phrasebook_version", "at", "room")}
                for r in held if r.get("comment")][:max(0, min(int(last), 200))]
    return {"total": len(held), "mechanisms": list(by_mechanism.values()),
            "versions": versions, "comments": comments}


# ══════════════════════════════════════════════════════════════════════════════
# LE RIGHE VECCHIE DEL FRASARIO — importate una volta, pseudonime
# ══════════════════════════════════════════════════════════════════════════════

def _import_legacy(raw: Dict[str, Any]) -> bool:
    """Le righe di `feedback.jsonl` (15 dic 2026) entrano qui come
    `voice.understand`, con la frase nel riferimento e il parlante al posto
    dell'ORCID. Una volta per file: il segno (`legacy`) ricorda quale file e
    quante righe. → True se ha cambiato `raw`."""
    try:
        from . import phrasebook_feedback as old
        path = old.legacy_path()
    except Exception:                                       # noqa: BLE001
        return False
    if path is None or not path.is_file():
        return False
    done = raw.get("legacy") or {}
    if done.get("path") == str(path):
        return False
    from .voice_archive import speaker_of
    held = raw.setdefault("records", {})
    rows = old.legacy_rows()
    imported = 0
    for row in rows:
        moment = _parse(row.get("at")) or now()
        worked = row.get("worked")
        record = {
            "mechanism": "voice.understand",
            "verdict": None if worked is None else ("up" if worked else "down"),
            "comment": str(row.get("note") or "")[:COMMENT_MAX],
            "ref": {k: v for k, v in (
                ("phrase", _short(row.get("phrase_id"))),
                ("text", _short(row.get("text"), SAID_MAX))) if v},
            "engine": _short(row.get("engine")), "engine_version": "",
            "phrasebook_version": "", "role": "", "tool": _short(row.get("tool")),
            "language": _short(row.get("language"), 20), "room": _short(row.get("room")),
            "client": "phrasebook-feedback (imported)",
            "speaker": speaker_of(row.get("orcid")),
            "at": _iso(moment), "changed_at": None, "pseudonymous": True,
            "checks": {}, "legacy": True,
        }
        record["id"] = f"fb-{moment.strftime('%Y%m%dT%H%M%SZ')}-{secrets.token_hex(6)}"
        held[record["id"]] = record
        imported += 1
    raw["legacy"] = {"path": str(path), "rows": imported, "at": _iso(now()),
                     "file_kept": True, "file_carries_orcid": True}
    return True


def legacy() -> Dict[str, Any]:
    return dict(_loaded().get("legacy") or {})


# ══════════════════════════════════════════════════════════════════════════════
# LA CARTA DEL NODO, e l'esportazione
# ══════════════════════════════════════════════════════════════════════════════

SUBMIT = "/v1/ai-feedback"


def public() -> Dict[str, Any]:
    """Il blocco `ai_feedback` di `GET /v1/node`: se raccoglie, per quali
    meccanismi, dove si manda. Un client mostra i pollici solo dove il nodo li
    raccoglie."""
    s = settings()
    return {"on": s["enabled"],
            "mechanisms": s["mechanisms"] if s["enabled"] else [],
            "submit": SUBMIT, "mine": "/v1/me/ai-feedback",
            "comment_max": COMMENT_MAX, "comment_required": False,
            "verdicts": list(VERDICTS),
            "pseudonymous": True, "anonymous": False}


EXPORT_COLUMNS = ("id", "mechanism", "verdict", "comment", "engine",
                  "engine_version", "phrasebook_version", "role", "tool",
                  "language", "room", "at", "changed_at", "speaker", "ref_archive",
                  "ref_recording", "ref_transcript_version", "ref_proposals",
                  "ref_call", "ref_phrase", "ref_asset", "ref_path", "ref_text",
                  "audio_file")


def _export_row(record: Dict[str, Any], audio_file: str = "") -> Dict[str, Any]:
    """La riga che esce: con la stanza (decisione di E.D. del 1 gen 2027:
    senza non si sa di che cosa si parla), col parlante e mai l'ORCID."""
    ref = record.get("ref") or {}
    row = {k: record.get(k) for k in EXPORT_COLUMNS if not k.startswith("ref_")}
    for key in REF_KEYS:
        value = ref.get(key)
        row[f"ref_{key}"] = " ".join(value) if isinstance(value, list) else value
    row["audio_file"] = audio_file
    return row


def export(*, by: Optional[str], purpose: str, filters: Dict[str, str],
           with_audio: bool = True) -> Tuple[bytes, Dict[str, Any]]:
    """Per la task force del frasario e per ARC: i riscontri, e — se chiesto —
    gli audio a cui si riferiscono, **solo quelli conservati con consenso**,
    presi dall'esportazione dell'archivio (`voice_archive.bundle_audio`). Uno
    zip con `feedback.csv`, `feedback.jsonl`, `README.txt` e, con gli audio,
    `audio/` e `audio-manifest.csv`. Scritto nel registro delle esportazioni
    dell'archivio (`what: ai-feedback`): un registro solo di chi ha portato via
    dati da questo nodo."""
    import zipfile
    from . import voice_archive
    chosen = select(**filters)
    buffer = io.BytesIO()
    sent_audio: Dict[str, str] = {}
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        if with_audio:
            wanted = sorted({str((r.get("ref") or {}).get("archive") or "")
                             for r in chosen} - {""})
            sent_audio = voice_archive.bundle_audio(bundle, wanted,
                                                    manifest="audio-manifest.csv")
        rows = [_export_row(r, sent_audio.get(str((r.get("ref") or {}).get("archive") or ""), ""))
                for r in chosen]
        text = io.StringIO()
        writer = csv.DictWriter(text, fieldnames=list(EXPORT_COLUMNS))
        writer.writeheader()
        for r in rows:
            writer.writerow({k: "" if r.get(k) is None else r.get(k) for k in EXPORT_COLUMNS})
        bundle.writestr("feedback.csv", text.getvalue())
        bundle.writestr("feedback.jsonl", "".join(
            json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
        bundle.writestr("README.txt", _export_readme(purpose, len(rows), len(sent_audio)))
    logged = {"at": _iso(now()), "by": voice_archive._norm(by) if by else None,
              "what": "ai-feedback", "purpose": str(purpose or ""),
              "filters": {k: v for k, v in filters.items() if v},
              "count": len(rows), "feedback_ids": [r["id"] for r in rows],
              "ids": sorted(sent_audio)}
    voice_archive._log_export(logged)
    return buffer.getvalue(), logged


def _export_readme(purpose: str, count: int, audio: int) -> str:
    return (
        "StratiGraph - feedback on the AI tools\n"
        f"purpose: {purpose or '(not said)'}\n"
        f"feedback: {count}\n"
        f"recordings: {audio} (only those kept with consent)\n\n"
        "These data are PSEUDONYMOUS, NOT ANONYMOUS. No name and no ORCID are\n"
        "in them; `room` says where it happened, and `speaker` is a code made by one node, the same code\n"
        "in the feedback and in the recordings. A voice identifies who speaks,\n"
        "and a comment is free text: it may say more than it should. Use them\n"
        "only to make the AI tools work and to improve them, do not try to\n"
        "identify anybody, do not pass them on, and delete them when the work\n"
        "they were exported for is done.\n")


def as_phrasebook_csv(known: Iterable[Dict[str, Any]] = ()) -> str:
    """Il CSV della task force del frasario (`GET /v1/phrasebook/feedback.csv`),
    dai riscontri `voice.understand` che nominano una frase o il testo detto.
    Le colonne del frasario più quelle del riscontro; per la persona il
    PARLANTE (`speaker`) e non più l'ORCID; la stanza resta (`room`)."""
    by_id: Dict[str, Dict[str, Any]] = {}
    for phrase in known:
        pid = str(phrase.get("id") or "")
        lang = str(phrase.get("language") or "")
        if pid:
            by_id[f"{pid}:{lang}"] = phrase
            by_id.setdefault(pid, phrase)
    header = ["phrase_id", "language", "family", "tool", "phrase_text",
              "said_text", "worked", "note", "room", "speaker", "at", "engine",
              "phrasebook_version", "feedback_id"]
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(header)
    for record in reversed(select(mechanism="voice.understand")):
        ref = record.get("ref") or {}
        full = str(ref.get("phrase") or "")
        if not full and not ref.get("text"):
            continue
        pid, _sep, tail = full.partition(":")
        lang = str(record.get("language") or tail or "")
        phrase = by_id.get(f"{pid}:{lang}") or by_id.get(pid) or {}
        verdict = record.get("verdict")
        writer.writerow([
            pid, lang, str(phrase.get("family") or ""),
            str(record.get("tool") or phrase.get("tool") or ""),
            str(phrase.get("text") or ""), str(ref.get("text") or ""),
            "" if verdict is None else ("yes" if verdict == "up" else "no"),
            str(record.get("comment") or ""),
            # la stanza resta; niente ORCID: il parlante, come nell'archivio
            str(record.get("room") or ""), str(record.get("speaker") or ""), str(record.get("at") or ""),
            str(record.get("engine") or ""),
            str(record.get("phrasebook_version") or ""), str(record.get("id"))])
    return buffer.getvalue()
