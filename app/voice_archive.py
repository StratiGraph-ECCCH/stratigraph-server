"""Gli audio che si conservano, e con quale permesso (E.D., 29 dic 2026).

Per la fase del progetto europeo — circa diciotto mesi, fino a metà 2028 — gli
audio della voce si conservano, **anche quelli dei comandi**, per capire dove
il sistema sbaglia e migliorarlo. Questo cambia la decisione del 28 dicembre
che trattava i comandi come copie volanti: in fase di raccolta l'audio di un
comando resta, con la trascrizione, la frase del frasario riconosciuta e
l'esito (confermato, corretto, annullato).

## Un fatto dello strumento, non dello scavo

Un audio di comando dice come ha funzionato un attrezzo, non che cosa c'è in
una US. Lo stesso ragionamento di `phrasebook_feedback.py`: non va nel grafo di
una stanza, perché metterlo lì sporcherebbe la documentazione di uno scavo con
il collaudo di uno strumento. Le registrazioni di una stanza
(`recordings.py`) restano quello che sono: questo archivio è un'altra cosa,
accanto, nel **suo** spazio dei nomi del bucket (`voice-archive/…`), mai fra i
digest degli asset. Una pulizia che butta un audio scaduto qui non può toccare
il diario di una stanza neanche quando i byte sono gli stessi: sono due
oggetti.

## Pseudonimi, NON anonimi

Nell'archivio non entrano né ORCID né nome. Entra al più un identificativo di
parlante (`speaker`, `spk-…`), un HMAC dell'iD con un segreto che sta nel
registro del nodo e non nel bucket: serve a misurare per voce, e chi ha solo
l'archivio non risale alla persona. Ma **la voce identifica chi parla**: togliere
il nome rende questi dati PSEUDONIMI, non anonimi. Lo ha scritto E.D. e va
ripetuto ovunque: dire «anonimizzati» sarebbe falso, e nei testi che vede
l'utente non compare (`tests/test_gli_audio_conservati.py` lo controlla). Il
segreto è l'«informazione aggiuntiva tenuta separatamente» che fa di un dato
uno pseudonimo; chi gestisce il nodo, che ha registro e archivio, può
ricollegare: è per questo che il consenso tolto si sa trovare (`forget`).

Neanche la stanza entra: un nome di stanza più un'ora bastano spesso a dire chi
c'era. Il collegamento ai riscontri del frasario passa per la FRASE (`phrase`),
mai per la riga del riscontro: quella porta l'ORCID, e unirle per riga
ricollegherebbe la voce all'iD.

## La scadenza sta sull'oggetto

Ventiquattro mesi mobili dal giorno della registrazione (scelta di E.D. del 29
dic, in attesa del responsabile della protezione dei dati del CNR); il periodo
è un'impostazione del nodo. La data di morte si scrive **su ogni oggetto** —
nei metadati dell'audio (`expires-at`) e nella sua scheda — così un oggetto sa
da sé quando muore, e la pulizia (`purge`) legge l'oggetto, non la
configurazione. Cambiare il periodo vale per le registrazioni nuove.

## Due interruttori, tutt'e due accesi di fabbrica

* **del nodo** (`enabled`): spento, non si conserva niente per nessuno;
* **della persona** (consenso dato o tolto): letto **a ogni registrazione**,
  prima di leggere i byte. Chi non ha mai detto niente vale come
  `consent_default` — acceso per la fase di progetto.

Chi toglie il consenso ferma le registrazioni future; i suoi audio già tenuti
escono subito da ogni esportazione e restano fino alla loro scadenza, a meno
che la persona (o un gestore) chieda di buttarli adesso (`forget`). Che cosa
debba succedere di default è una domanda aperta per E.D. (referto del 29 dic).

## Il testo che l'utente vede è una BOZZA

`DISCLAIMER` dice che cosa si conserva, per quanto, a che scopo, che i dati
sono pseudonimi e non anonimi, e come si toglie il consenso. È una bozza
dichiarata (`status: "draft"`, `approved: false`): la formulazione definitiva
passa dalla parte etica del progetto e dal responsabile della protezione dei
dati del CNR, e il codice non la spaccia per approvata.
"""

from __future__ import annotations

import calendar
import datetime as _dt
import hashlib
import hmac
import io
import json
import os
import pathlib
import secrets
import threading
import zipfile
from typing import Any, Dict, Iterable, Iterator, List, Optional, Tuple

#: lo spazio dei nomi nel bucket: mai una chiave di 64 caratteri esadecimali,
#: così nessun elenco degli asset la scambia per un digest
PREFIX = "voice-archive/"

#: i due modi della voce (riunione T7.3, 15 dic 2026), come in `recordings`
KINDS = ("command", "diary")
KIND_WORDS = {"command": "command", "comando": "command",
              "diary": "diary", "diario": "diary"}

#: l'esito di un comando, come lo dice chi l'ha confermato
OUTCOMES = ("confirmed", "corrected", "cancelled")
OUTCOME_WORDS = {"confirmed": "confirmed", "confermato": "confirmed",
                 "corrected": "corrected", "corretto": "corrected",
                 "cancelled": "cancelled", "canceled": "cancelled",
                 "annullato": "cancelled"}

#: ventiquattro mesi mobili dal giorno della registrazione (E.D., 29 dic 2026)
DEFAULT_RETENTION_MONTHS = 24
#: il tetto: un periodo più lungo non lo decide un campo di una pagina
MAX_RETENTION_MONTHS = 60

#: un audio più grande di così non è un comando né un'ora di diario compressa
MAX_BYTES = int(os.environ.get("EM_VOICE_ARCHIVE_MAX_BYTES") or 200 * 1024 * 1024)

#: i campi della scheda che si possono completare dopo (la trascrizione del
#: diario arriva più tardi, l'esito dopo la conferma)
LATER_FIELDS = ("transcript", "final_text", "phrase", "outcome", "engine", "language")

UTC = _dt.timezone.utc
_lock = threading.Lock()
_MEMORY: Dict[str, Any] = {}


# ══════════════════════════════════════════════════════════════════════════════
# IL TEMPO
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
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def now() -> _dt.datetime:
    return _dt.datetime.now(UTC)


def add_months(moment: _dt.datetime, months: int) -> _dt.datetime:
    """`moment` più `months` mesi di calendario; il 31 di un mese corto è
    l'ultimo giorno di quel mese (29 febbraio + 12 mesi = 28 febbraio)."""
    total = moment.month - 1 + int(months)
    year, month = moment.year + total // 12, total % 12 + 1
    day = min(moment.day, calendar.monthrange(year, month)[1])
    return moment.replace(year=year, month=month, day=day)


def recorded_at(declared: Any, received: _dt.datetime) -> _dt.datetime:
    """Il giorno della registrazione: quello che dice chi registra, se si legge
    e non sta nel futuro del nodo (dieci minuti di tolleranza per l'orologio del
    campo); altrimenti il momento in cui il nodo l'ha ricevuto. Un'ora
    dichiarata nel passato anticipa la scadenza, mai la allunga."""
    said = _parse(declared)
    if said is None or said > received + _dt.timedelta(minutes=10):
        return received
    return said


# ══════════════════════════════════════════════════════════════════════════════
# LE IMPOSTAZIONI DEL NODO E I CONSENSI — nel registro, non nel bucket
# ══════════════════════════════════════════════════════════════════════════════

def _path() -> Optional[pathlib.Path]:
    from . import transfer
    root = transfer._root()
    return (root / "voice-archive.json") if root is not None else None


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
        os.chmod(tmp, 0o600)              # porta il segreto dello pseudonimo
    except OSError:
        pass
    tmp.replace(path)


def _norm(orcid: Optional[str]) -> str:
    from .people import normalize
    return normalize(orcid) or str(orcid or "").strip()


def settings() -> Dict[str, Any]:
    """`{enabled, retention_months, consent_default, set_by, set_at}`.
    Accesi di fabbrica per la fase di progetto (E.D., 29 dic 2026)."""
    raw = _read()
    try:
        months = int(raw.get("retention_months") or DEFAULT_RETENTION_MONTHS)
    except (TypeError, ValueError):
        months = DEFAULT_RETENTION_MONTHS
    return {"enabled": bool(raw.get("enabled", True)),
            "retention_months": max(1, min(MAX_RETENTION_MONTHS, months)),
            "consent_default": bool(raw.get("consent_default", True)),
            "until": str(raw.get("until") or ""),
            "set_by": raw.get("set_by"), "set_at": str(raw.get("set_at") or "")}


def set_settings(*, enabled: Optional[bool] = None,
                 retention_months: Optional[int] = None,
                 consent_default: Optional[bool] = None,
                 until: Optional[str] = None,
                 by: Optional[str] = None) -> Dict[str, Any]:
    """Cambia l'interruttore del nodo, il periodo, il consenso di chi non ha
    detto niente, la fine dichiarata della fase di raccolta (`until`, una data
    AAAA-MM-GG o vuota: si dice ai client, non spegne niente da sola).
    ValueError per un periodo fuori da 1–60 mesi o una data che non si legge:
    niente scritto."""
    if until:
        try:
            _dt.date.fromisoformat(str(until).strip())
        except ValueError:
            raise ValueError(f"`until` is a date as YYYY-MM-DD, not {until!r}") from None
    if retention_months is not None:
        months = int(retention_months)
        if months < 1 or months > MAX_RETENTION_MONTHS:
            raise ValueError(f"the retention period is 1 to {MAX_RETENTION_MONTHS} "
                             f"months, not {months}")
    with _lock:
        raw = _read()
        if enabled is not None:
            raw["enabled"] = bool(enabled)
        if retention_months is not None:
            raw["retention_months"] = int(retention_months)
        if consent_default is not None:
            raw["consent_default"] = bool(consent_default)
        if until is not None:
            raw["until"] = str(until).strip()
        raw["set_by"] = by
        raw["set_at"] = _iso(now())
        _write(raw)
    return settings()


def _secret() -> bytes:
    """Il segreto dello pseudonimo, fatto la prima volta. Sta nel registro del
    nodo, accanto ai consensi, e mai nel bucket: è quello che separa l'archivio
    dalla persona."""
    with _lock:
        raw = _read()
        value = str(raw.get("secret") or "")
        if not value:
            value = secrets.token_hex(32)
            raw["secret"] = value
            _write(raw)
    return value.encode("ascii")


def speaker_of(orcid: Optional[str]) -> Optional[str]:
    """L'identificativo di parlante: un HMAC dell'iD col segreto del nodo,
    accorciato. Lo stesso iD dà lo stesso parlante su questo nodo, e su un
    altro nodo un altro. Senza iD, nessun parlante."""
    who = _norm(orcid)
    if not who:
        return None
    digest = hmac.new(_secret(), who.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"spk-{digest[:16]}"


def consent(orcid: Optional[str]) -> Dict[str, Any]:
    """Il consenso di una persona, letto adesso: `{given, basis, at, by}`.
    `basis` è `explicit` se la persona (o un gestore per lei) l'ha detto,
    `default` se vale l'impostazione del nodo."""
    who = _norm(orcid)
    told = (_read().get("consents") or {}).get(who) if who else None
    if isinstance(told, dict) and "given" in told:
        return {"given": bool(told["given"]), "basis": "explicit",
                "at": told.get("at"), "by": told.get("by"),
                "disclaimer_version": str(told.get("disclaimer_version") or "")}
    return {"given": settings()["consent_default"], "basis": "default",
            "at": None, "by": None, "disclaimer_version": ""}


def set_consent(orcid: str, given: bool, *, by: Optional[str] = None,
                disclaimer_version: str = "") -> Dict[str, Any]:
    """Dato o tolto, con la versione del testo che la persona aveva davanti."""
    who = _norm(orcid)
    if not who:
        raise ValueError("a consent belongs to somebody: there is no iD here")
    with _lock:
        raw = _read()
        consents = raw.setdefault("consents", {})
        consents[who] = {"given": bool(given), "at": _iso(now()),
                         "by": _norm(by) if by else who,
                         "disclaimer_version": str(disclaimer_version or "")}
        _write(raw)
    return consent(who)


def withdrawn_speakers() -> List[str]:
    """I parlanti di chi ha tolto il consenso adesso: le loro voci non escono."""
    consents = _read().get("consents") or {}
    return sorted(s for s in (speaker_of(who) for who, told in consents.items()
                              if isinstance(told, dict) and told.get("given") is False)
                  if s)


def may_keep(orcid: Optional[str]) -> Tuple[bool, str]:
    """I due interruttori, letti a questa registrazione e non prima.
    → `(True, "")` o `(False, perché)`: `node_off`, `consent_withdrawn`."""
    if not settings()["enabled"]:
        return False, "node_off"
    if not consent(orcid)["given"]:
        return False, "consent_withdrawn"
    return True, ""


# ══════════════════════════════════════════════════════════════════════════════
# I BYTE E LE SCHEDE — nel bucket, nel loro spazio dei nomi
# ══════════════════════════════════════════════════════════════════════════════

class InMemoryVoiceBlobs:
    """Le prove, e un nodo a cui non si è dato un posto."""

    def __init__(self) -> None:
        self._objects: Dict[str, Tuple[bytes, str, Dict[str, str]]] = {}
        self._lock = threading.Lock()

    def put(self, key: str, data: bytes, media_type: str, meta: Dict[str, str]) -> None:
        with self._lock:
            self._objects[key] = (bytes(data), media_type, dict(meta))

    def get(self, key: str) -> Optional[bytes]:
        held = self._objects.get(key)
        return None if held is None else held[0]

    def head(self, key: str) -> Optional[Dict[str, Any]]:
        held = self._objects.get(key)
        if held is None:
            return None
        return {"size": len(held[0]), "media_type": held[1], "meta": dict(held[2])}

    def delete(self, key: str) -> bool:
        with self._lock:
            return self._objects.pop(key, None) is not None

    def keys(self) -> Iterator[str]:
        yield from sorted(self._objects)


class DirectoryVoiceBlobs:
    """Una cartella: `<id>.audio` coi suoi metadati accanto (`<id>.audio.meta`)
    e `<id>.json`. Quello che usa un nodo da campo su un volume."""

    def __init__(self, root: "str | os.PathLike[str]") -> None:
        self.root = pathlib.Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> pathlib.Path:
        name = str(key)[len(PREFIX):] if str(key).startswith(PREFIX) else str(key)
        if not name or "/" in name or "\\" in name or name.startswith("."):
            raise ValueError(f"not a key of the voice archive: {key!r}")
        return self.root / name

    def put(self, key: str, data: bytes, media_type: str, meta: Dict[str, str]) -> None:
        path = self._path(key)
        side = path.with_name(path.name + ".meta")
        tmp = side.with_name(side.name + ".part")
        tmp.write_text(json.dumps({"media_type": media_type, "meta": meta}), "utf-8")
        tmp.replace(side)
        tmp = path.with_name(path.name + ".part")
        tmp.write_bytes(data)
        tmp.replace(path)

    def get(self, key: str) -> Optional[bytes]:
        try:
            return self._path(key).read_bytes()
        except (FileNotFoundError, ValueError):
            return None

    def head(self, key: str) -> Optional[Dict[str, Any]]:
        try:
            path = self._path(key)
            size = path.stat().st_size
        except (FileNotFoundError, ValueError):
            return None
        info: Dict[str, Any] = {}
        try:
            info = json.loads(path.with_name(path.name + ".meta").read_text("utf-8"))
        except (OSError, ValueError):
            info = {}
        return {"size": size, "media_type": str(info.get("media_type") or ""),
                "meta": dict(info.get("meta") or {})}

    def delete(self, key: str) -> bool:
        try:
            path = self._path(key)
        except ValueError:
            return False
        existed = path.is_file()
        path.unlink(missing_ok=True)
        path.with_name(path.name + ".meta").unlink(missing_ok=True)
        return existed

    def keys(self) -> Iterator[str]:
        for path in sorted(self.root.iterdir()):
            if path.is_file() and not path.name.endswith((".meta", ".part")):
                yield PREFIX + path.name


class S3VoiceBlobs:
    """Il bucket del nodo, nel prefisso `voice-archive/`. PutObject coi metadati
    (`x-amz-meta-expires-at`), GetObject, HeadObject, DeleteObject,
    ListObjectsV2: niente politiche, niente ciclo di vita del fornitore — la
    scadenza la fa rispettare il nodo, perché sta sull'oggetto e un nodo da
    campo su un volume deve fare la stessa cosa."""

    def __init__(self, endpoint: str, access_key: str, secret_key: str,
                 bucket: str, secure: bool = True) -> None:
        from . import s3client
        self._client = s3client.make_client(endpoint, access_key, secret_key, secure)
        self.bucket = bucket
        self.endpoint = endpoint
        s3client.ensure_bucket(self._client, bucket)

    def put(self, key: str, data: bytes, media_type: str, meta: Dict[str, str]) -> None:
        self._client.put_object(Bucket=self.bucket, Key=key, Body=bytes(data),
                                ContentLength=len(data), ContentType=media_type,
                                Metadata={k: str(v) for k, v in meta.items()})

    def get(self, key: str) -> Optional[bytes]:
        from . import s3client
        try:
            answer = self._client.get_object(Bucket=self.bucket, Key=key)
        except s3client.client_error():
            return None
        return s3client.read_body(answer)

    def head(self, key: str) -> Optional[Dict[str, Any]]:
        from . import s3client
        try:
            stat = self._client.head_object(Bucket=self.bucket, Key=key)
        except s3client.client_error():
            return None
        return {"size": int(stat.get("ContentLength") or 0),
                "media_type": str(stat.get("ContentType") or ""),
                "meta": dict(stat.get("Metadata") or {})}

    def delete(self, key: str) -> bool:
        existed = self.head(key) is not None
        self._client.delete_object(Bucket=self.bucket, Key=key)
        return existed

    def keys(self) -> Iterator[str]:
        from . import s3client
        for item in s3client.iter_objects(self._client, self.bucket, prefix=PREFIX):
            yield str(item.get("key") or "")


def blobs_from_env(environ: Optional[Dict[str, str]] = None) -> Any:
    """Il bucket del nodo quando c'è (o `EM_VOICE_ARCHIVE_BUCKET`), una cartella
    altrimenti (`EM_VOICE_ARCHIVE_DIR`, o accanto alle istantanee), la memoria
    per ultima — la stessa scala dei salvataggi di Blender."""
    env = dict(environ if environ is not None else os.environ)
    from .assets import _s3_settings
    s3 = _s3_settings(env)
    if s3:
        return S3VoiceBlobs(s3["endpoint"], s3["access_key"], s3["secret_key"],
                            env.get("EM_VOICE_ARCHIVE_BUCKET") or s3["bucket"],
                            secure=s3["secure"])
    directory = env.get("EM_VOICE_ARCHIVE_DIR")
    if directory:
        return DirectoryVoiceBlobs(directory)
    beside = env.get("EM_SNAPSHOT_DIR")
    if beside:
        return DirectoryVoiceBlobs(pathlib.Path(beside) / "voice-archive")
    return InMemoryVoiceBlobs()


def describe(blobs: Any) -> str:
    if isinstance(blobs, S3VoiceBlobs):
        return f"s3 ({blobs.endpoint}, bucket {blobs.bucket}, prefix {PREFIX})"
    if isinstance(blobs, DirectoryVoiceBlobs):
        return f"directory ({blobs.root})"
    return "memory (lost on restart)"


_BLOBS: Optional[Any] = None


def blobs() -> Any:
    global _BLOBS
    if _BLOBS is None:
        _BLOBS = blobs_from_env()
    return _BLOBS


def use(store: Any) -> None:
    """Le prove, e chi vuole un altro posto."""
    global _BLOBS
    _BLOBS = store


def _audio_key(entry_id: str) -> str:
    return f"{PREFIX}{entry_id}.audio"


def _record_key(entry_id: str) -> str:
    return f"{PREFIX}{entry_id}.json"


def _id_of(key: str) -> str:
    name = key[len(PREFIX):] if key.startswith(PREFIX) else key
    return name.rsplit(".", 1)[0]


def _valid_id(entry_id: str) -> bool:
    return bool(entry_id) and len(entry_id) <= 64 and all(
        c.isalnum() or c in "-_" for c in entry_id)


# ══════════════════════════════════════════════════════════════════════════════
# L'ARCHIVIO
# ══════════════════════════════════════════════════════════════════════════════

def _word(value: Any, words: Dict[str, str], field: str) -> Optional[str]:
    raw = str(value or "").strip().lower()
    if not raw:
        return None
    if raw not in words:
        raise ValueError(f"`{field}` is one of {sorted(set(words.values()))}, not {value!r}")
    return words[raw]


def keep(data: bytes, *, orcid: Optional[str], kind: str, media_type: str = "",
         transcript: str = "", final_text: str = "", phrase: str = "",
         outcome: str = "", engine: str = "", language: str = "",
         recorded: Any = None, tool: str = "", path: str = "",
         seconds: Any = None, disclaimer_version: str = "",
         interpreter: str = "",
         at: Optional[_dt.datetime] = None) -> Dict[str, Any]:
    """Tiene un audio, se i due interruttori lo permettono adesso.

    → la scheda con `kept: True`, o `{"kept": False, "why": …}` senza aver
    scritto niente. ValueError per un modo o un esito che non esistono, o per
    zero byte. L'iD serve solo a leggere il consenso e a fare il parlante: non
    si scrive da nessuna parte."""
    allowed, why = may_keep(orcid)
    if not allowed:
        return {"kept": False, "why": why}
    the_kind = _word(kind, KIND_WORDS, "kind")
    if the_kind is None:
        raise ValueError(f"`kind` is one of {list(KINDS)}: say which voice this is")
    the_outcome = _word(outcome, OUTCOME_WORDS, "outcome")
    if not data:
        raise ValueError("empty body: there is no audio in zero bytes")
    if len(data) > MAX_BYTES:
        raise ValueError(f"this audio is {len(data)} bytes, over the {MAX_BYTES} "
                         f"the voice archive takes")
    received = at or now()
    when = recorded_at(recorded, received)
    months = settings()["retention_months"]
    expires = add_months(when, months)
    if expires <= received:
        # dichiarata più vecchia del periodo intero: è già morta, non si scrive
        return {"kept": False, "why": "already_expired"}
    stamp = when.strftime("%Y%m%dT%H%M%SZ")
    entry_id = f"va-{stamp}-{secrets.token_hex(6)}"
    record = {
        "id": entry_id, "kind": the_kind,
        "recorded_at": _iso(when), "received_at": _iso(received),
        "expires_at": _iso(expires), "retention_months": months,
        "speaker": speaker_of(orcid),
        "consent": consent(orcid)["basis"],
        "transcript": str(transcript or ""), "final_text": str(final_text or ""),
        "phrase": str(phrase or "").strip(), "outcome": the_outcome,
        "engine": str(engine or "").strip(), "language": str(language or "").strip(),
        "tool": str(tool or "").strip(),
        "path": str(path or "").strip(),
        "seconds": _seconds(seconds),
        "interpreter": str(interpreter or "").strip(),
        "disclaimer_version": str(disclaimer_version or "").strip(),
        "media_type": str(media_type or "application/octet-stream"),
        "size": len(data), "sha256": hashlib.sha256(data).hexdigest(),
        "pseudonymous": True,
    }
    meta = {"expires-at": record["expires_at"], "recorded-at": record["recorded_at"],
            "kind": the_kind, "entry": entry_id}
    store = blobs()
    store.put(_audio_key(entry_id), data, record["media_type"], meta)
    store.put(_record_key(entry_id), _record_bytes(record), "application/json", meta)
    return {"kept": True, **record}


def _seconds(value: Any) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return round(number, 3) if number >= 0 else None


def _record_bytes(record: Dict[str, Any]) -> bytes:
    return json.dumps(record, ensure_ascii=False, indent=1, sort_keys=True).encode("utf-8")


def get(entry_id: str) -> Optional[Dict[str, Any]]:
    if not _valid_id(entry_id):
        return None
    raw = blobs().get(_record_key(entry_id))
    if raw is None:
        return None
    try:
        record = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    return record if isinstance(record, dict) else None


def audio(entry_id: str) -> Optional[Tuple[bytes, str]]:
    if not _valid_id(entry_id):
        return None
    store = blobs()
    data = store.get(_audio_key(entry_id))
    if data is None:
        return None
    head = store.head(_audio_key(entry_id)) or {}
    return data, str(head.get("media_type") or "application/octet-stream")


def complete(entry_id: str, orcid: Optional[str], changes: Dict[str, Any],
             *, operator: bool = False) -> Optional[Dict[str, Any]]:
    """Completa la scheda: la trascrizione del diario arriva dopo, l'esito dopo
    la conferma. Solo chi ha parlato (lo stesso parlante) o un gestore; la
    scadenza non si tocca mai. None se non c'è; PermissionError se non è sua."""
    record = get(entry_id)
    if record is None:
        return None
    if not operator and (not record.get("speaker")
                         or record.get("speaker") != speaker_of(orcid)):
        raise PermissionError("only who spoke, or somebody who looks after the "
                              "node, completes this entry")
    for field in LATER_FIELDS:
        if field not in changes or changes[field] is None:
            continue
        if field == "outcome":
            record["outcome"] = _word(changes[field], OUTCOME_WORDS, "outcome")
        else:
            record[field] = str(changes[field]).strip() if field in (
                "phrase", "engine", "language") else str(changes[field])
    record["completed_at"] = _iso(now())
    head = blobs().head(_audio_key(entry_id)) or {}
    meta = dict(head.get("meta") or {}) or {"expires-at": record["expires_at"],
                                             "entry": entry_id}
    blobs().put(_record_key(entry_id), _record_bytes(record), "application/json", meta)
    return record


def entries() -> List[Dict[str, Any]]:
    """Le schede, le più recenti prima. Una scheda illeggibile si salta."""
    out = []
    for key in blobs().keys():
        if key.endswith(".json"):
            record = get(_id_of(key))
            if record is not None:
                out.append(record)
    out.sort(key=lambda r: str(r.get("recorded_at") or ""), reverse=True)
    return out


def select(*, kind: str = "", phrase: str = "", outcome: str = "",
           speaker: str = "", since: str = "", until: str = "",
           consented_only: bool = False) -> List[Dict[str, Any]]:
    """Le schede che rispondono ai filtri. `consented_only`: solo le voci di chi
    il consenso non l'ha tolto (né allora né adesso)."""
    the_kind = _word(kind, KIND_WORDS, "kind") if kind else None
    the_outcome = _word(outcome, OUTCOME_WORDS, "outcome") if outcome else None
    out_of = set(withdrawn_speakers()) if consented_only else set()
    start, end = _parse(since), _parse(until)
    wanted_phrase = str(phrase or "").strip()
    found = []
    for record in entries():
        if the_kind and record.get("kind") != the_kind:
            continue
        if the_outcome and record.get("outcome") != the_outcome:
            continue
        if wanted_phrase and not _same_phrase(record.get("phrase"), wanted_phrase):
            continue
        if speaker and record.get("speaker") != speaker:
            continue
        moment = _parse(record.get("recorded_at"))
        if start and (moment is None or moment < start):
            continue
        if end and (moment is None or moment > end):
            continue
        if consented_only and record.get("speaker") in out_of:
            continue
        found.append(record)
    return found


def _same_phrase(held: Any, wanted: str) -> bool:
    """`A21` trova `A21` e `A21:it`; `A21:it` trova solo quella lingua."""
    have = str(held or "").strip()
    if not have:
        return False
    if ":" in wanted:
        return have == wanted
    return have.split(":", 1)[0] == wanted


def remove(entry_id: str) -> bool:
    if not _valid_id(entry_id):
        return False
    store = blobs()
    gone = store.delete(_audio_key(entry_id))
    gone = store.delete(_record_key(entry_id)) or gone
    return gone


def purge(at: Optional[_dt.datetime] = None) -> Dict[str, Any]:
    """Butta quello che è scaduto, leggendo la data SULL'OGGETTO.

    La scheda dice `expires_at`; se la scheda manca o non si legge, vale
    `expires-at` nei metadati dell'audio. Un oggetto senza nessuna delle due
    date non si butta (non si indovina) e si conta in `undated`, così chi
    guarda la pagina lo vede."""
    moment = at or now()
    store = blobs()
    removed, kept, undated = [], 0, []
    ids = sorted({_id_of(k) for k in store.keys() if k.endswith((".json", ".audio"))})
    for entry_id in ids:
        record = get(entry_id)
        dies = _parse((record or {}).get("expires_at"))
        if dies is None:
            head = store.head(_audio_key(entry_id)) or store.head(_record_key(entry_id)) or {}
            dies = _parse((head.get("meta") or {}).get("expires-at"))
        if dies is None:
            undated.append(entry_id)
            continue
        if dies <= moment:
            remove(entry_id)
            removed.append(entry_id)
        else:
            kept += 1
    return {"removed": removed, "kept": kept, "undated": undated, "at": _iso(moment)}


def forget(orcid: str) -> List[str]:
    """Butta adesso gli audio di questa persona, trovati col suo parlante."""
    who = speaker_of(orcid)
    if not who:
        return []
    gone = []
    for record in entries():
        if record.get("speaker") == who and remove(str(record.get("id"))):
            gone.append(str(record.get("id")))
    return gone


def summary() -> Dict[str, Any]:
    """Quanti, di che modo, con che esito, e la prima scadenza."""
    held = entries()
    by_kind = {k: 0 for k in KINDS}
    by_outcome: Dict[str, int] = {o: 0 for o in OUTCOMES}
    by_outcome["none"] = 0
    first = None
    size = 0
    for record in held:
        by_kind[str(record.get("kind"))] = by_kind.get(str(record.get("kind")), 0) + 1
        by_outcome[str(record.get("outcome") or "none")] = by_outcome.get(
            str(record.get("outcome") or "none"), 0) + 1
        size += int(record.get("size") or 0)
        dies = str(record.get("expires_at") or "")
        if dies and (first is None or dies < first):
            first = dies
    return {"entries": len(held), "bytes": size, "by_kind": by_kind,
            "by_outcome": by_outcome, "first_expiry": first}


def by_phrase(feedback: Iterable[Dict[str, Any]] = ()) -> List[Dict[str, Any]]:
    """Per ogni frase: quanti audio, con quale esito, e quanti riscontri dal
    campo dicono che non ha funzionato. Il legame con `phrasebook_feedback`
    passa per la FRASE e mai per la riga. (Dal 1 gen 2027 la riga non porta
    più l'ORCID ma lo stesso parlante di qui, `ai_feedback.py`: la regola resta,
    perché una frase è quello che si confronta.)"""
    table: Dict[str, Dict[str, Any]] = {}

    def row(pid: str) -> Dict[str, Any]:
        return table.setdefault(pid, {"phrase": pid, "audio": 0,
                                      "outcomes": {o: 0 for o in OUTCOMES},
                                      "feedback_worked": 0, "feedback_failed": 0})
    for record in entries():
        pid = str(record.get("phrase") or "").split(":", 1)[0]
        if not pid:
            continue
        r = row(pid)
        r["audio"] += 1
        if record.get("outcome") in OUTCOMES:
            r["outcomes"][record["outcome"]] += 1
    for told in feedback:
        pid = str(told.get("phrase_id") or "").split(":", 1)[0]
        if not pid or pid not in table:
            continue
        if told.get("worked") is True:
            table[pid]["feedback_worked"] += 1
        elif told.get("worked") is False:
            table[pid]["feedback_failed"] += 1
    out = list(table.values())
    out.sort(key=lambda r: (-(r["outcomes"]["corrected"] + r["outcomes"]["cancelled"]
                              + r["feedback_failed"]), r["phrase"]))
    return out


# ══════════════════════════════════════════════════════════════════════════════
# L'ESPORTAZIONE — solo con consenso, e resta scritta
# ══════════════════════════════════════════════════════════════════════════════

#: le colonne del manifesto, nell'ordine in cui escono
EXPORT_COLUMNS = ("id", "file", "kind", "recorded_at", "expires_at", "speaker",
                  "language", "phrase", "path", "outcome", "transcript", "final_text",
                  "engine", "interpreter", "seconds", "tool", "media_type", "size",
                  "sha256")

_EXTENSIONS = {"audio/ogg": "ogg", "audio/opus": "opus", "audio/webm": "webm",
               "audio/wav": "wav", "audio/x-wav": "wav", "audio/wave": "wav",
               "audio/mpeg": "mp3", "audio/mp4": "m4a", "audio/aac": "aac",
               "audio/flac": "flac"}


def _extension(media_type: str) -> str:
    return _EXTENSIONS.get(str(media_type or "").split(";", 1)[0].strip().lower(), "bin")


def _exports_path() -> Optional[pathlib.Path]:
    from . import transfer
    root = transfer._root()
    return (root / "voice-archive-exports.jsonl") if root is not None else None


_EXPORTS_MEMORY: List[Dict[str, Any]] = []


def _log_export(entry: Dict[str, Any]) -> None:
    path = _exports_path()
    with _lock:
        if path is None:
            _EXPORTS_MEMORY.append(dict(entry))
            return
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")


def exports() -> List[Dict[str, Any]]:
    """Chi ha esportato, quando, per chi, con quali filtri, quali schede."""
    path = _exports_path()
    if path is None:
        return [dict(e) for e in _EXPORTS_MEMORY]
    if not path.is_file():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            value = json.loads(line)
        except ValueError:
            continue
        if isinstance(value, dict):
            out.append(value)
    return out


def export(*, by: Optional[str], purpose: str, filters: Dict[str, str]) -> Tuple[bytes, Dict[str, Any]]:
    """Un insieme di prova, per la task force del frasario o per ARC.

    Solo dagli audio conservati con consenso: chi l'ha tolto — anche dopo aver
    parlato — non esce. Uno zip con `manifest.csv`, `manifest.jsonl`,
    `README.txt` e `audio/<id>.<ext>`; e una riga nel registro delle
    esportazioni con chi, quando, per che cosa, e quali schede."""
    chosen = select(consented_only=True, **filters)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        rows = _bundle(bundle, chosen, manifest="manifest.csv",
                       jsonl="manifest.jsonl")
        bundle.writestr("README.txt", _export_readme(purpose, len(rows)))
    logged = {"at": _iso(now()), "by": _norm(by) if by else None,
              "purpose": str(purpose or ""), "filters": {k: v for k, v in filters.items() if v},
              "count": len(rows), "ids": [r["id"] for r in rows]}
    _log_export(logged)
    return buffer.getvalue(), logged


def _bundle(bundle: "zipfile.ZipFile", chosen: Iterable[Dict[str, Any]], *,
            manifest: str, jsonl: str = "") -> List[Dict[str, Any]]:
    """Gli audio di `chosen` in `audio/<id>.<ext>`, e il manifesto. → le righe
    del manifesto (una per audio che c'era davvero)."""
    import csv
    rows = []
    for record in chosen:
        got = audio(str(record["id"]))
        if got is None:
            continue
        name = f"audio/{record['id']}.{_extension(record.get('media_type', ''))}"
        bundle.writestr(name, got[0])
        rows.append({**{k: record.get(k, "") for k in EXPORT_COLUMNS}, "file": name})
    text = io.StringIO()
    writer = csv.DictWriter(text, fieldnames=list(EXPORT_COLUMNS))
    writer.writeheader()
    for r in rows:
        writer.writerow({k: "" if r.get(k) is None else r.get(k) for k in EXPORT_COLUMNS})
    bundle.writestr(manifest, text.getvalue())
    if jsonl:
        bundle.writestr(jsonl, "".join(
            json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    return rows


def bundle_audio(bundle: "zipfile.ZipFile", ids: Iterable[str], *,
                 manifest: str = "audio-manifest.csv") -> Dict[str, str]:
    """Per l'esportazione dei riscontri sull'AI (`ai_feedback.export`): gli
    audio nominati, **solo quelli di chi il consenso non l'ha tolto**, con la
    stessa regola e lo stesso manifesto di `export`. → `{id: file nello zip}`."""
    wanted = {str(i) for i in ids if i}
    out_of = set(withdrawn_speakers())
    chosen = []
    for entry_id in sorted(wanted):
        record = get(entry_id)
        if record is None or record.get("speaker") in out_of:
            continue
        chosen.append(record)
    rows = _bundle(bundle, chosen, manifest=manifest)
    return {r["id"]: r["file"] for r in rows}


def _export_readme(purpose: str, count: int) -> str:
    return (
        "StratiGraph voice archive - test set\n"
        f"purpose: {purpose or '(not said)'}\n"
        f"entries: {count}\n\n"
        "These recordings are PSEUDONYMOUS, NOT ANONYMOUS. No name and no ORCID\n"
        "is in them, and `speaker` is a code made by one node; but a voice\n"
        "identifies who speaks. Use them only to make the voice tools work and\n"
        "to improve them, do not try to identify the speakers, do not pass them\n"
        "on, and delete them when the work they were exported for is done.\n"
        "Every entry carries its own expiry date (`expires_at`): after it, the\n"
        "node has deleted its copy, and yours should go too.\n")


# ══════════════════════════════════════════════════════════════════════════════
# IL TESTO CHE L'UTENTE VEDE — una BOZZA, dichiarata tale
# ══════════════════════════════════════════════════════════════════════════════

DISCLAIMER_VERSION = "draft-2026-12-29"

#: Mai la parola «anonimizzati»: la voce identifica chi parla. Le prove lo
#: controllano su ogni lingua.
DISCLAIMER: Dict[str, Dict[str, Any]] = {
    "it": {
        "title": "Gli audio della voce si conservano",
        "draft_notice": ("BOZZA - questo testo non è ancora approvato. La formulazione "
                         "definitiva passa dalla parte etica del progetto e dal "
                         "responsabile della protezione dei dati del CNR."),
        "paragraphs": [
            "Durante la fase di ricerca del progetto europeo StratiGraph, questo nodo "
            "conserva gli audio di quello che dici al microfono: i comandi e il diario.",
            "Con ogni audio si tengono la trascrizione, la frase del frasario che il "
            "sistema ha riconosciuto, l'esito (confermato, corretto o annullato), il "
            "motore che ha trascritto e la data. Non si tengono il tuo nome, il tuo "
            "ORCID, né la stanza in cui stavi lavorando.",
            "Servono soltanto a far funzionare il riconoscimento della voce e a "
            "migliorarlo: capire quali frasi il sistema sbaglia, provare nuovi motori. "
            "Non servono a valutare chi parla, e non entrano nella documentazione dello "
            "scavo.",
            "Ogni audio si cancella da sé {months} mesi dopo il giorno in cui è stato "
            "registrato.",
            "Al posto del tuo nome c'è un codice. Ma la voce identifica chi parla: per "
            "questo questi dati sono pseudonimi, non anonimi.",
            "Possono essere dati, solo se hai lasciato il consenso, al gruppo di lavoro "
            "del frasario e ai partner che sviluppano il riconoscimento della voce, "
            "come insieme di prova. Ogni consegna resta scritta sul nodo.",
            "Puoi togliere il consenso quando vuoi, dalle impostazioni di StratiField o "
            "chiedendolo a chi gestisce il nodo: da quel momento i tuoi audio non si "
            "registrano più e non escono più dal nodo. Puoi anche chiedere che quelli "
            "già conservati si cancellino subito.",
        ],
        "consent_on": "Lascio che i miei audio si conservino",
        "consent_off": "Non conservare i miei audio",
    },
    "en": {
        "title": "Voice recordings are kept",
        "draft_notice": ("DRAFT - this text is not approved yet. The final wording goes "
                         "through the project's ethics work and CNR's data protection "
                         "officer."),
        "paragraphs": [
            "During the research phase of the European project StratiGraph, this node "
            "keeps the recordings of what you say into the microphone: commands and "
            "diary.",
            "With each recording it keeps the transcript, the phrasebook phrase the "
            "system recognised, the outcome (confirmed, corrected or cancelled), the "
            "engine that transcribed it and the date. It does not keep your name, "
            "your ORCID, or the room you were working in.",
            "They are used only to make voice recognition work and to improve it: to "
            "see which phrases the system gets wrong, to try new engines. They are not "
            "used to assess the person speaking, and they do not enter the "
            "documentation of the excavation.",
            "Each recording deletes itself {months} months after the day it was made.",
            "A code stands in place of your name. But a voice identifies the person "
            "speaking: that is why these data are pseudonymous, not anonymous.",
            "Only if you have left your consent on, they may be given as a test set to "
            "the phrasebook working group and to the partners who build the voice "
            "recognition. Every hand-over is recorded on the node.",
            "You can withdraw consent at any time, in StratiField's settings or by "
            "asking whoever runs the node: from then on your voice is no longer "
            "recorded and your recordings no longer leave the node. You can also ask "
            "for the ones already kept to be deleted at once.",
        ],
        "consent_on": "Let my recordings be kept",
        "consent_off": "Do not keep my recordings",
    },
}


def disclaimer(lang: str = "") -> Dict[str, Any]:
    """Il testo, in una lingua (`it`, `en`; un'altra ripiega sull'inglese) o in
    tutte. Sempre con `status: draft` e `approved: false`."""
    months = settings()["retention_months"]

    def one(code: str) -> Dict[str, Any]:
        base = DISCLAIMER[code]
        return {"language": code, "title": base["title"],
                "draft_notice": base["draft_notice"],
                "paragraphs": [p.format(months=months) for p in base["paragraphs"]],
                "consent_on": base["consent_on"], "consent_off": base["consent_off"]}
    head = {"version": DISCLAIMER_VERSION, "status": "draft", "approved": False,
            "approval_pending": ["project ethics", "CNR data protection officer"],
            "retention_months": months, "pseudonymous": True, "anonymous": False}
    code = str(lang or "").strip().lower()[:2]
    if code:
        return {**head, **one(code if code in DISCLAIMER else "en")}
    return {**head, "languages": sorted(DISCLAIMER),
            "texts": {c: one(c) for c in sorted(DISCLAIMER)}}


#: dove si deposita un audio: SENZA la stanza. Il contratto proposto da
#: StratiField (29 dic 2026) diceva `/v1/rooms/{room}/voice-archive`; la stanza
#: nel percorso è un dato che l'archivio non deve avere, e StratiField
#: sostituisce `{room}` solo se c'è
DEPOSIT = "/v1/voice/archive"


def _flat(code: str, months: int) -> str:
    base = DISCLAIMER[code]
    return "\n\n".join([base["title"], base["draft_notice"],
                         *[p.format(months=months) for p in base["paragraphs"]]])


def public() -> Dict[str, Any]:
    """Il blocco `archive` della carta del nodo, nella forma del contratto di
    StratiField (`docs/VOICE-ARCHIVE-CONTRACT.md` di quel repository): se
    conserva, fino a quando dura la raccolta, per quanto un audio, il testo
    (una BOZZA) per lingua, dove si dice il consenso e dove si deposita."""
    s = settings()
    months = s["retention_months"]
    out = {"on": s["enabled"],
           "retention_months": months,
           # i giorni sono un'approssimazione per chi li vuole: la verità sono
           # i mesi di calendario, e la data scritta su ogni oggetto
           "retention_days": round(months * 365.25 / 12),
           "disclaimer": {"version": DISCLAIMER_VERSION, "status": "draft",
                          "approved": False,
                          "text": {c: _flat(c, months) for c in sorted(DISCLAIMER)},
                          "url": "/v1/voice/disclaimer"},
           "consent": "/v1/me/voice-consent",
           "consent_default": s["consent_default"],
           "deposit": DEPOSIT,
           "pseudonymous": True, "anonymous": False}
    if s["until"]:
        out["until"] = s["until"]
    return out


# ══════════════════════════════════════════════════════════════════════════════
# IL GIRO DELLA PULIZIA
# ══════════════════════════════════════════════════════════════════════════════

def purge_enabled() -> bool:
    return os.environ.get("EM_VOICE_ARCHIVE_PURGE", "1") != "0"


async def loop() -> None:
    """Una pulizia all'accensione (dopo un minuto) e poi ogni sei ore. Non
    ferma il nodo: una pulizia caduta si dice nel log e si riprova al giro."""
    import asyncio
    import logging
    log = logging.getLogger("stratigraph.voice")
    every = float(os.environ.get("EM_VOICE_ARCHIVE_PURGE_EVERY") or 6 * 3600)
    await asyncio.sleep(float(os.environ.get("EM_VOICE_ARCHIVE_PURGE_DELAY") or 60))
    while True:
        try:
            said = await asyncio.to_thread(purge)
            if said["removed"] or said["undated"]:
                log.info("voice archive: %d expired removed, %d kept, %d without a date",
                         len(said["removed"]), said["kept"], len(said["undated"]))
        except Exception as exc:          # noqa: BLE001
            log.warning("voice archive: the purge failed: %s", exc)
        await asyncio.sleep(every)
