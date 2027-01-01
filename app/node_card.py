"""LA CARTA DEL NODO DICE DI CHI È FIGLIO E CHI LO GESTISCE
(1 gen 2027, MICRO-angolo-1, dallo studio «chi sono e dove lavoro»).

La porta di EMStudio scrive «nodo da campo · figlio di CNR-ISPC» e, a chi manca
dall'elenco, «chiedi a chi gestisce il nodo». Tutte e due le cose le legge
dalla carta pubblica (`GET /v1/node`): questo modulo le tiene.

## Il genitore

Letto dal gemellaggio accettato (`twinning.accepted`, lato campo): il nome che
l'istituzionale dà a sé stesso, quello con cui firma il biglietto (`issuer`, il
`from` della busta). Se quel nome manca, il nome con cui il campo lo tiene
nella lista di fiducia. Vuoto se il gemellaggio manca o se la sua campagna è
finita: finita la campagna il campo non manda e non prende più niente da lui
(`twinning.ended`), e dirsi figlio di chi non ascolta più confonderebbe.
Solo il nome: nessuna chiave, nessuna impronta, nessun indirizzo.

Due istituzionali per un campo si accettano (`twinning`, «due istituzionali per
un campo»): la carta dice il gemellaggio accettato più di recente fra quelli
vivi, e `parents` li dice tutti, dal più recente.

## Chi gestisce

Una riga libera scritta dal gestore nella console: una persona o un ufficio.
Vuota di fabbrica, e MAI riempita da sola con gli operatori del registro: la
carta la legge chiunque, e un nome finisce lì solo perché chi gestisce il nodo
ce l'ha scritto sapendolo. Sta nel registro del nodo (`node-card.json`, accanto
a `twinning.json`); ogni cambio va nel registro degli eventi.
"""

from __future__ import annotations

import datetime
import json
import os
import pathlib
import re
import threading
from typing import Any, Dict, List, Optional

from . import transfer, twinning

#: quanto è lunga la riga, al massimo: una persona o un ufficio, non una lettera
MANAGED_BY_MAX = 160

_lock = threading.Lock()
_MEMORY: Dict[str, Any] = {}


def _path() -> Optional[pathlib.Path]:
    root = transfer._root()
    return (root / "node-card.json") if root is not None else None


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


# ── il genitore ──────────────────────────────────────────────────────────────

def parents(*, today: Optional[datetime.date] = None) -> List[str]:
    """I nomi degli istituzionali che hanno gemellato questo nodo e la cui
    campagna non è finita, dal gemellaggio accettato più di recente."""
    alive = []
    for name, entry in twinning.accepted().items():
        if twinning.ended(entry.get("campaign_ends"), today=today):
            continue
        said = str(entry.get("issuer") or "").strip() or str(name or "").strip()
        if said:
            alive.append((str(entry.get("used_at") or ""), said))
    alive.sort(reverse=True)
    seen: List[str] = []
    for _, said in alive:
        if said not in seen:
            seen.append(said)
    return seen


def parent(*, today: Optional[datetime.date] = None) -> str:
    """Il nome del nodo genitore, o ''."""
    got = parents(today=today)
    return got[0] if got else ""


# ── chi gestisce ─────────────────────────────────────────────────────────────

def managed_by_entry() -> Dict[str, Any]:
    """`{text, set_by, set_at}`; `text` vuoto di fabbrica."""
    raw = _read().get("managed_by") or {}
    return {"text": str(raw.get("text") or ""), "set_by": raw.get("set_by"),
            "set_at": str(raw.get("set_at") or "")}


def managed_by() -> str:
    return managed_by_entry()["text"]


# IL CONSIGLIO (1 gen 2027, MICRO «le parole e un consiglio»): la riga nasce
# vuota e il nodo non la riempie mai da sé, quindi su un nodo da campo o
# istituzionale appena fatto la porta non ha un nome da dare a chi chiede
# l'accesso, e la frase «non sei in elenco» dell'ingresso col nome resta senza
# rimando. Lo dicono, con le stesse parole, il preflight e il controllo del tipo
# di nodo nella console: un consiglio, mai un errore, mai un avvio impedito.
# Sul nodo personale non serve: chi lo gestisce è chi lo usa.
ADVICE_KINDS = ("field", "institutional")


def advice(kind: str) -> Dict[str, str]:
    """`{it, en}`: la frase del consiglio per quel tipo di nodo. Il rimando
    della frase «non sei in elenco» c'è solo dove c'è l'ingresso col nome, cioè
    sul campo (`field_entry`)."""
    if kind == "field":
        it_why = ("la porta non ha un nome da dare a chi chiede l'accesso, e la frase «non sei in "
                  "elenco» dell'ingresso col nome resta senza rimando")
        en_why = ("the door has no name to give whoever asks for access, and the «not on the "
                  "list» sentence of the login by name points nowhere")
    else:
        it_why = "la porta non ha un nome da dare a chi chiede l'accesso"
        en_why = "the door has no name to give whoever asks for access"
    return {"it": (f"Nessuno ha scritto chi gestisce questo nodo: {it_why}. Scrivilo nella "
                   "console, Salute del nodo › La carta del nodo › Chi gestisce questo nodo (una "
                   "persona o un ufficio)."),
            "en": (f"Nobody has written who manages this node: {en_why}. Write it in the "
                   "console, Node health › The node's card › Who manages this node (a person or "
                   "an office).")}


def managed_by_on_disk(environ: Optional[Dict[str, str]] = None) -> str:
    """La riga come la troverà il server, letta senza il server: dalla stessa
    cartella in cui il registro delle persone tiene `node-card.json`
    (`people.people_store_from_env`). Non crea niente; '' se la cartella non è
    dichiarata (il nodo terrà la carta in memoria, e nascerà vuota) o se il
    file non c'è o non si legge. Per il preflight, che gira prima del server."""
    env = dict(environ if environ is not None else os.environ)
    directory = (env.get("EM_PEOPLE_DIR") or env.get("EM_ACL_DIR")
                 or env.get("EM_SNAPSHOT_DIR") or "").strip()
    if not directory:
        return ""
    try:
        data = json.loads((pathlib.Path(directory) / "node-card.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    raw = (data.get("managed_by") or {}) if isinstance(data, dict) else {}
    return str(raw.get("text") or "").strip() if isinstance(raw, dict) else ""


def clean(text: Any) -> str:
    """Una riga: gli a capo e gli spazi ripetuti diventano uno spazio.
    ValueError oltre `MANAGED_BY_MAX` caratteri."""
    line = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(line) > MANAGED_BY_MAX:
        raise ValueError(f"who manages this node is one line of at most {MANAGED_BY_MAX} "
                         f"characters (this one has {len(line)}): a person or an office. "
                         "Nothing was written")
    return line


def set_managed_by(text: Any, *, by: Optional[str]) -> Dict[str, Any]:
    """Scrive la riga (vuota la toglie). Restituisce `managed_by_entry()` e,
    in `before`, quello che c'era."""
    line = clean(text)
    with _lock:
        raw = _read()
        before = str((raw.get("managed_by") or {}).get("text") or "")
        raw["managed_by"] = {"text": line, "set_by": by,
                             "set_at": datetime.datetime.now(datetime.timezone.utc)
                             .isoformat(timespec="seconds").replace("+00:00", "Z")}
        _write(raw)
    return {**managed_by_entry(), "before": before}
