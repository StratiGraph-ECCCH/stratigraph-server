"""LA PERSONA CHE VIAGGIA (1 gen 2027, MICRO-angolo-5, dallo studio «chi sono e
dove lavoro»; E.D., 12:44: dentro lo scope del 21 gennaio).

Dall'angolo-4 una persona ha su un nodo la sua lingua e la sua immagine
(`app/my_account.py`). Qui quei due dati viaggiano fra centro e campo, nella
stessa busta firmata e con la stessa lista di fiducia delle persone
(`app/transfer.py`): nel pacchetto (andata col biglietto o con l'esportazione,
ritorno con l'esportazione dal campo) e nella riconciliazione
(`POST /v1/sync/people`), che il campo chiama anche a ogni giro di
sincronizzazione. Le password, i gettoni e l'e-mail restano a casa, come prima.

════════════════════════════════════════════════════════════════════════════════
## 1 · CHI VINCE

Il dato cambiato per ULTIMO DALLA PERSONA STESSA, con la data e il nodo
d'origine accanto (`lang_at`/`lang_from`, `picture_at`/`picture_from`). A pari
data vince il nome di nodo che viene dopo in ordine alfabetico: una regola
arbitraria, ma uguale sui due nodi, così i due finiscono d'accordo.

Un gestore non scavalca la persona. Il gestore può solo TOGLIERE un'immagine
(angolo-4): quel gesto vale sul suo nodo, e lì ferma le immagini più vecchie che
arrivano da fuori; non viaggia, perché toglierebbe l'immagine della persona
dove nessun gestore l'ha chiesto. Un'immagine messa dalla persona DOPO il gesto
del gestore torna a valere, qui e altrove.

Il nome non viaggia con questa regola: tiene quelle di `name_from` (28 dic
2026). Lo scrive ORCID a un accesso con ORCID, o il gestore in Persone; un
pacchetto lo riempie solo dove manca, come prima. Sul campo il cognome è anche
la chiave dell'ingresso col nome, e un nome che cambia da solo cambierebbe la
porta di tutti (referto, domanda 1).

## 2 · L'OROLOGIO

Ogni nodo scrive le date col suo orologio. Chi riceve le riporta al suo
(`app/clock.py`, «un sistema di riferimento dichiarato»): la busta porta
`made_at`, l'ora di chi l'ha fatta, e chi la apre confronta con la sua ora
d'arrivo. Lo scarto, viaggio compreso (pochi secondi), si toglie dalle date che
arrivano. Sotto `IN_STEP` secondi non si conta: è il viaggio, non l'orologio.

Quando non si sa: un dato scritto prima che la macchina ripartisse (il
`boot_id` di Linux è cambiato: un Pi senza batteria tampone riparte a un'ora
qualunque) ha una data di un orologio che non c'è più. Chi lo manda lo dice
(`clock: "unknown"`), e chi lo riceve lo data all'ora in cui arriva, e lo dice
nel resoconto e nel registro degli eventi. Vuol dire che vince su quello che
c'era: la persona l'ha cambiato dopo l'ultima volta che i due nodi si erano
parlati, o poco prima, e nessuno lo butta via in silenzio. Il pacchetto a mano
(un file che viaggia giorni) non ha scarto da misurare: le sue date valgono
come scritte, perché un nodo che fa un pacchetto ha la rete e l'ora giusta.

## 3 · L'IMMAGINE PASSA PER ULTIMA

I dati viaggiano come righe corte (data, nodo, impronta dell'immagine). I byte
dell'immagine (il JPEG di 256 px dell'angolo-4, 15–30 KB) vanno dopo, uno per
richiesta, da una porta loro (`POST /v1/sync/people/picture`), quando tutto il
resto è già arrivato: una linea povera che cade a metà lascia la lingua già
scritta, e l'immagine al giro dopo. Finché i byte non arrivano il nodo tiene
l'immagine di prima e sa quale aspetta (`picture_wait_*`). I byte si provano:
impronta uguale a quella annunciata, un JPEG, al massimo 1 MB, 256 × 256 dove
Pillow c'è. Non si ricodificano: l'impronta deve restare la stessa sui due nodi.

Il pacchetto, che è un file, porta le immagini dentro, dopo le persone, fino a
`PACKAGE_PICTURES_MAX` byte in tutto; le altre arrivano al primo giro.

Togliere viaggia quanto mettere: la persona che toglie la sua immagine lascia
una data senza impronta, e la data vince come vincerebbe un'immagine nuova.

## 4 · UN NODO VECCHIO

La busta resta alla versione 1: un nodo di prima legge i campi che conosce e
ignora gli altri (provato con la versione pubblicata, referto). Un nodo di
prima non risponde alla porta delle immagini: il giro lo dice e va avanti.
"""

from __future__ import annotations

import base64
import datetime as _dt
from typing import Any, Dict, Iterable, List, Optional, Tuple

#: sotto questo scarto (secondi) le date si prendono come sono: è il viaggio
IN_STEP = 2.0
#: quanti byte di immagini porta al massimo un pacchetto (un file a mano)
PACKAGE_PICTURES_MAX = 4 * 1024 * 1024
#: quante righe al massimo in una busta (come `MAX_RECONCILE`)
MAX_ROWS = 1000

#: le chiavi di una riga, e nient'altro: la prova che le password restano a
#: casa le legge da qui
ROW_KEYS = frozenset({"orcid", "lang", "picture"})
LANG_KEYS = frozenset({"value", "at", "from", "clock"})
PICTURE_KEYS = frozenset({"sha", "at", "from", "clock"})

UTC = _dt.timezone.utc


def _parse(text: Any) -> Optional[_dt.datetime]:
    if not text or not isinstance(text, str):
        return None
    try:
        moment = _dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _iso(moment: _dt.datetime) -> str:
    return moment.astimezone(UTC).replace(microsecond=0).isoformat()


def now() -> str:
    return _iso(_dt.datetime.now(UTC))


def boot() -> Optional[str]:
    from . import clock
    return clock.boot_id()


def skew_of(made_at: Any, received: Optional[_dt.datetime] = None) -> float:
    """Di quanti secondi l'orologio di chi ha fatto la busta era avanti rispetto
    al mio (viaggio compreso). 0 sotto `IN_STEP`, o quando `made_at` non si legge."""
    said = _parse(made_at)
    if said is None:
        return 0.0
    here = received or _dt.datetime.now(UTC)
    seconds = (said - here).total_seconds()
    return 0.0 if abs(seconds) < IN_STEP else round(seconds)


def _here_time(at: Any, skew: float) -> Optional[str]:
    moment = _parse(at)
    if moment is None:
        return None
    return _iso(moment - _dt.timedelta(seconds=skew))


def _key(at: Optional[str], origin: Optional[str]) -> Tuple[str, str]:
    moment = _parse(at)
    return (_iso(moment) if moment else "", str(origin or ""))


# ── i segni che la persona lascia sul suo nodo ───────────────────────────────

def mark_lang(person: Any, lang: Optional[str], me: str) -> None:
    person.lang, person.lang_at = lang, now()
    person.lang_from, person.lang_boot = me or None, boot()


def mark_picture(person: Any, sha: str, me: str) -> None:
    person.picture_at, person.picture_sha = now(), sha
    person.picture_from, person.picture_boot = me or None, boot()
    person.picture_by = None
    _clear_wait(person)


def mark_removed(person: Any, me: str, *, by_manager: bool) -> None:
    """Togliere lascia una data senza impronta. Quella della persona viaggia;
    quella del gestore resta qui (`picture_by: manager`)."""
    person.picture_at, person.picture_sha = now(), None
    person.picture_from, person.picture_boot = me or None, boot()
    person.picture_by = "manager" if by_manager else None
    _clear_wait(person)


def _clear_wait(person: Any) -> None:
    person.picture_wait_sha = person.picture_wait_at = person.picture_wait_from = None


# ── la riga che viaggia ──────────────────────────────────────────────────────

def _clock(written_boot: Optional[str]) -> Optional[str]:
    here = boot()
    return "unknown" if (written_boot and here and written_boot != here) else None


def row_of(person: Any) -> Optional[Dict[str, Any]]:
    """La riga di una persona: solo quello che la persona ha scelto, con data e
    nodo d'origine. None se non ha scelto niente."""
    row: Dict[str, Any] = {"orcid": person.orcid}
    if person.lang_at:
        lang = {"value": person.lang, "at": person.lang_at, "from": person.lang_from}
        if _clock(getattr(person, "lang_boot", None)):
            lang["clock"] = "unknown"
        row["lang"] = lang
    if person.picture_at and getattr(person, "picture_by", None) != "manager":
        picture = {"sha": person.picture_sha, "at": person.picture_at,
                   "from": person.picture_from}
        if _clock(getattr(person, "picture_boot", None)):
            picture["clock"] = "unknown"
        row["picture"] = picture
    return row if len(row) > 1 else None


def rows_of(people: Iterable[Any]) -> List[Dict[str, Any]]:
    out = []
    for person in people:
        if getattr(person, "corrected_to", None):
            continue
        row = row_of(person)
        if row:
            out.append(row)
    return out[:MAX_ROWS]


def pictures_for(rows: Iterable[Dict[str, Any]], *, limit: Optional[int] = None) -> Dict[str, str]:
    """I byte delle immagini di queste righe, in base64, fino a `limit` byte
    (`PACKAGE_PICTURES_MAX`)."""
    from . import my_account
    limit = PACKAGE_PICTURES_MAX if limit is None else limit
    out: Dict[str, str] = {}
    total = 0
    for row in rows:
        sha = (row.get("picture") or {}).get("sha")
        if not sha:
            continue
        jpeg = my_account.PICTURES.get(row["orcid"])
        if jpeg is None or my_account.fingerprint(jpeg) != sha:
            continue
        if total + len(jpeg) > limit:
            continue
        total += len(jpeg)
        out[row["orcid"]] = base64.b64encode(jpeg).decode()
    return out


# ── i byte che arrivano ──────────────────────────────────────────────────────

def good_jpeg(jpeg: Optional[bytes], sha: str) -> bool:
    """I byte annunciati con questa impronta: la stessa impronta, un JPEG, al
    massimo 1 MB, 256 × 256 dove Pillow c'è. Non si ricodificano."""
    from . import my_account
    if not jpeg or not sha or len(jpeg) > my_account.PICTURE_MAX_BYTES:
        return False
    if my_account.fingerprint(jpeg) != sha or my_account.sniff(jpeg) != "jpeg":
        return False
    if my_account.pillow_ok():
        import io

        from PIL import Image
        try:
            with Image.open(io.BytesIO(jpeg)) as img:
                side = my_account.PICTURE_SIDE
                if img.format != "JPEG" or img.size != (side, side):
                    return False
        except Exception:                          # noqa: BLE001 — un file che non si apre
            return False
    return True


def decode(text: Any) -> Optional[bytes]:
    try:
        return base64.b64decode(str(text or ""), validate=True) or None
    except (ValueError, TypeError):
        return None


def take_bytes(person: Any, sha: str, jpeg: bytes, *, by: str) -> bool:
    """I byte dell'immagine che questo nodo aspettava: presa se l'impronta è
    quella attesa e i byte sono buoni."""
    from . import my_account, people
    if not sha or getattr(person, "picture_wait_sha", None) != sha or not good_jpeg(jpeg, sha):
        return False
    my_account.PICTURES.put(person.orcid, jpeg)
    person.picture_at, person.picture_sha = person.picture_wait_at, sha
    person.picture_from, person.picture_boot = person.picture_wait_from, boot()
    person.picture_by = None
    _clear_wait(person)
    people.registry().put(person)
    people.log_event("person.picture_arrived", by=by, orcid=person.orcid,
                     origin=person.picture_from, bytes=len(jpeg))
    return True


# ── applicare le righe di un altro nodo ──────────────────────────────────────

def take_rows(rows: Iterable[Dict[str, Any]], *, sender: str, skew: float = 0.0,
          pictures: Optional[Dict[str, str]] = None, only: Optional[Iterable[str]] = None,
          by: Optional[str] = None) -> Dict[str, Any]:
    """Le righe di `sender`, riportate al mio orologio (`skew`), dove vincono.

    Tocca solo persone che questo nodo ha già nel registro (e, con `only`,
    solo quelle). → `{lang, picture, removed, waiting, unknown_clock, notes}`,
    liste di iD."""
    from . import my_account, people
    reg = people.registry()
    allowed = set(only) if only is not None else None
    pictures = pictures or {}
    who = by or f"node:{sender}"
    out: Dict[str, Any] = {"lang": [], "picture": [], "removed": [], "waiting": [],
                           "unknown_clock": [], "notes": []}
    for raw in list(rows or [])[:MAX_ROWS]:
        if not isinstance(raw, dict):
            continue
        orcid = people.normalize(raw.get("orcid"))
        if not orcid or (allowed is not None and orcid not in allowed):
            continue
        person = reg.get(orcid)
        if person is None or person.corrected_to:
            continue
        changed = False
        lang = raw.get("lang") if isinstance(raw.get("lang"), dict) else None
        if lang and lang.get("at"):
            at, unknown = _arrived_at(lang, skew)
            value = lang.get("value")
            try:
                value = my_account.check_lang(value)
            except my_account.AccountRefused:
                out["notes"].append(f"{orcid}: the language {value!r} is not one of this node's")
                value = "?"
            if value != "?" and at and value != person.lang \
                    and _key(at, lang.get("from")) > _key(person.lang_at, person.lang_from):
                person.lang, person.lang_at, person.lang_from = value, at, lang.get("from") or None
                person.lang_boot = boot()
                changed = True
                out["lang"].append(orcid)
                if unknown:
                    out["unknown_clock"].append(orcid)
                people.log_event("person.lang_arrived", by=who, orcid=orcid, lang=value,
                                 origin=person.lang_from, **({"clock": "not_known"} if unknown else {}))
        picture = raw.get("picture") if isinstance(raw.get("picture"), dict) else None
        if picture and picture.get("at"):
            at, unknown = _arrived_at(picture, skew)
            sha = str(picture.get("sha") or "") or None
            origin = picture.get("from") or None
            waited = getattr(person, "picture_wait_sha", None)
            relevant = (bool(person.picture_sha or waited) if sha is None
                        else sha not in (person.picture_sha, waited))
            if at and relevant and _key(at, origin) > _standing(person):
                if unknown:
                    out["unknown_clock"].append(orcid)
                if sha is None:
                    my_account.PICTURES.remove(orcid)
                    person.picture_at, person.picture_sha = at, None
                    person.picture_from, person.picture_boot = origin, boot()
                    person.picture_by = None
                    _clear_wait(person)
                    out["removed"].append(orcid)
                    people.log_event("person.picture_removed", by=who, orcid=orcid, origin=origin,
                                     **({"clock": "not_known"} if unknown else {}))
                else:
                    person.picture_wait_sha, person.picture_wait_at = sha, at
                    person.picture_wait_from = origin
                    jpeg = decode(pictures.get(orcid)) if orcid in pictures else None
                    if jpeg is not None and take_bytes(person, sha, jpeg, by=who):
                        out["picture"].append(orcid)     # take_bytes ha scritto la persona
                        changed = False
                    else:
                        out["waiting"].append(orcid)
                        changed = True
        if changed:
            reg.put(person)
    return out


def _arrived_at(datum: Dict[str, Any], skew: float) -> Tuple[Optional[str], bool]:
    """La data di un dato, riportata al mio orologio; con l'orologio non noto,
    l'ora d'arrivo (e lo si dice)."""
    if datum.get("clock") == "unknown":
        return now(), True
    return _here_time(datum.get("at"), skew), False


def _standing(person: Any) -> Tuple[str, str]:
    """Il dato d'immagine che vale qui adesso, o quello che si aspetta: il più
    recente dei due. Il gesto del gestore conta con la sua data."""
    mine = _key(person.picture_at, person.picture_from) if person.picture_at else ("", "")
    wait = (_key(person.picture_wait_at, person.picture_wait_from)
            if getattr(person, "picture_wait_sha", None) else ("", ""))
    return max(mine, wait)


def waiting(people_list: Iterable[Any]) -> List[Dict[str, str]]:
    """Le immagini che questo nodo aspetta: `{orcid, sha}`."""
    return [{"orcid": p.orcid, "sha": p.picture_wait_sha} for p in people_list
            if getattr(p, "picture_wait_sha", None)]


def summary(report: Dict[str, Any]) -> Dict[str, int]:
    return {k: len(v) for k, v in report.items() if isinstance(v, list) and k != "notes"}
