"""IL MIO ACCOUNT QUI (1 gen 2027, MICRO-angolo-4, dallo studio «chi sono e dove
lavoro»; E.D., 12:44: dentro lo scope del 21 gennaio).

Fino a oggi una persona non aveva una porta per sé: la password la cambiava il
gestore (`POST /v1/admin/people/{orcid}/password`) o la persona alla prima
volta (`/v1/enrol`, `must_choose`), e nome, lingua e immagine non esistevano
come dati suoi. Qui ci sono le regole; le rotte stanno in `app/main.py`
(`/v1/me/profile`, `/v1/me/picture`, `/v1/me/password`, `/v1/people/{orcid}/picture`).

════════════════════════════════════════════════════════════════════════════════
## 1 · IL NOME SEGUE LA PROVENIENZA DI OGGI (`Person.name_from`, 28 dic 2026)

Il nome scritto da ORCID (`orcid`) si legge e basta: si cambia su orcid.org e il
nodo lo rilegge al prossimo accesso con ORCID. Il nome scritto a mano da chi
gestisce il nodo (`hand`), e quello senza provenienza (un pacchetto, la lista
degli accreditati, un registro di prima del 28 dicembre), lo cambia il gestore,
in Persone. La persona qui lo legge, con la frase che dice da dove viene e chi
lo cambia: `PATCH /v1/me/profile` con un nome diverso risponde 409 con la
ragione (`name_from_orcid` · `name_by_manager`). Lo stesso nome di prima passa:
un client che manda tutto il profilo non deve sbagliare.

## 2 · LA LINGUA

Una delle lingue della console (`LANGUAGES`, le stesse di `app/node_admin/
i18n.js`), o nessuna. È un dato della persona su questo nodo, con la data
(`lang_at`): la console e EMStudio la PROPONGONO, e decide chi legge, perché lo
schermo è del computer (MICRO-PT190, punto 3).

## 3 · L'IMMAGINE

PNG, JPEG o WebP, riconosciuti dai primi byte (il `Content-Type` di chi manda
non conta), al massimo 1 MB in arrivo (`PICTURE_MAX_BYTES`). Il nodo la
**ricodifica sempre**: raddrizzata secondo l'orientamento della fotocamera,
ritagliata al quadrato centrale, ridotta a 256 px, riscritta in JPEG senza un
solo metadato — via l'EXIF, la posizione, il programma, la data. Un file che
non si lascia aprire, o più grande di 40 milioni di pixel (una «bomba» che
pesa poco e si apre in gigabyte), è rifiutato prima di essere decodificato.

JPEG e non PNG o WebP: 256 px in JPEG stanno in 15–30 KB, leggibili da ogni
programma che la mostrerà (EMStudio, la console, Blender), e l'immagine dovrà
viaggiare fra centro e campo su linee povere (MICRO-angolo-5). La trasparenza
di un PNG diventa bianco.

Serve Pillow, che l'immagine del nodo installa dal 23 dicembre (il `Dockerfile`).
Dove manca, la porta risponde 501 e la capacità `my_account_picture` è falsa:
annunciare una porta che risponde sempre di no è un 501 travestito.

La legge chi ha un gettone di QUESTO nodo (`GET /v1/people/{orcid}/picture`):
i presenti di una stanza si riconoscono. Mai pubblica, mai nella carta del
nodo. Si toglie con un gesto (`DELETE /v1/me/picture`); il gestore può
toglierla (`DELETE /v1/admin/people/{orcid}/picture`) e non metterne una; una
persona tolta dal nodo perde anche l'immagine. Sta accanto al registro delle
persone, un file per persona (`pictures/<iD>.jpg`): il registro si legge a ogni
richiesta, e trenta immagini dentro il suo JSON lo renderebbero trenta volte
più lento.

## 4 · LA PASSWORD

Solo dove il nodo dà password sue (`node_kind.gives_field_passwords`: campo e
personali) o alla persona segnata come utente di collaudo: la stessa regola di
`POST /v1/admin/people/{orcid}/password`. Sull'istituzionale si entra con
ORCID, e la password si cambia su orcid.org. Chiede quella attuale (provata
sulla concessione diretta del nodo, come l'ingresso col nome), usa il minimo
dichiarato per la persona (`field_entry.min_length_for`) e la STESSA attesa
dell'ingresso col nome (`field_entry.WAITS`, MICRO-angolo-2): una password
attuale sbagliata conta come una password sbagliata all'ingresso, così la porta
nuova non diventa un modo di provarle senza attesa. Cambiata, **tutte le
sessioni della persona si chiudono** (`keycloak_admin.end_sessions`) e il nodo
ne apre subito una nuova con la password nuova, per chi l'ha cambiata: le altre
finestre e gli altri telefoni rientrano. Chi non ha ancora una password qui
sceglie la prima con la cartolina o dal gestore (`first_time`).
"""

from __future__ import annotations

import hashlib
import io
import os
import pathlib
import threading
from typing import Any, Dict, Optional

from . import node_kind

#: Le lingue della console (`app/node_admin/i18n.js`, `LOCALES`): una prova le
#: tiene uguali.
LANGUAGES = ("en", "it", "ro", "el", "es", "pl")

#: 1 MB in arrivo, prima di ogni decodifica
PICTURE_MAX_BYTES = 1024 * 1024
#: il lato dell'immagine che il nodo tiene
PICTURE_SIDE = 256
#: oltre questo, il file non si decodifica nemmeno (una bomba di decompressione)
PICTURE_MAX_PIXELS = 40_000_000
PICTURE_FORMATS = ("png", "jpeg", "webp")
PICTURE_MEDIA_TYPE = "image/jpeg"


class AccountRefused(Exception):
    """Un no con la sua ragione, il suo codice HTTP e le frasi in it e en (la
    forma di `access_requests.RequestRefused`)."""

    def __init__(self, status: int, reason: str, it: str, en: str, **extra: Any):
        super().__init__(en)
        self.status, self.reason, self.it, self.en = status, reason, it, en
        self.extra = extra

    def body(self) -> Dict[str, Any]:
        return {"detail": self.en, "reason": self.reason, "it": self.it, "en": self.en,
                **self.extra}


# ── 1 · il nome ──────────────────────────────────────────────────────────────

def name_words(name_from: Optional[str], managed_by: str = "") -> Dict[str, Any]:
    """Da dove viene il nome e chi lo cambia, in it e en."""
    if name_from == "orcid":
        return {"from": "orcid", "changed_by": "orcid",
                "it": ("Il tuo nome arriva da ORCID: lo cambi su orcid.org, e il nodo lo "
                       "rilegge al prossimo accesso con ORCID."),
                "en": ("Your name comes from ORCID: you change it on orcid.org, and the node "
                       "reads it again at your next log-in with ORCID.")}
    it = "Il tuo nome qui l'ha scritto chi gestisce il nodo: lo cambia lui, in Persone."
    en = "Your name here was written by whoever manages the node: they change it, in People."
    if managed_by:
        it += f" Lo gestisce: {managed_by}."
        en += f" It is managed by: {managed_by}."
    return {"from": name_from or None, "changed_by": "manager", "it": it, "en": en}


def refuse_name(name_from: Optional[str], managed_by: str = "") -> AccountRefused:
    words = name_words(name_from, managed_by)
    reason = "name_from_orcid" if words["changed_by"] == "orcid" else "name_by_manager"
    return AccountRefused(409, reason, words["it"], words["en"])


# ── 2 · la lingua ────────────────────────────────────────────────────────────

def check_lang(value: Any) -> Optional[str]:
    """La lingua normalizzata, None per «nessuna»; altrimenti un no."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    code = str(value).strip().lower().replace("_", "-").split("-")[0]
    if code not in LANGUAGES:
        raise AccountRefused(
            400, "unknown_language",
            f"Le lingue di questo nodo sono: {', '.join(LANGUAGES)}.",
            f"The languages of this node are: {', '.join(LANGUAGES)}.",
            languages=list(LANGUAGES))
    return code


# ── 3 · l'immagine ───────────────────────────────────────────────────────────

def pillow_ok() -> bool:
    import importlib.util
    return importlib.util.find_spec("PIL") is not None


def sniff(blob: bytes) -> Optional[str]:
    """Il formato dai primi byte: png · jpeg · webp, o None."""
    if blob.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if blob.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if len(blob) >= 12 and blob[:4] == b"RIFF" and blob[8:12] == b"WEBP":
        return "webp"
    return None


def too_big() -> AccountRefused:
    return AccountRefused(
        413, "picture_too_big",
        "L'immagine supera 1 MB: scegline una più leggera, il nodo la riduce comunque a "
        "256 pixel.",
        "The picture is over 1 MB: choose a lighter one, the node reduces it to 256 pixels "
        "anyway.", max_bytes=PICTURE_MAX_BYTES)


def _not_an_image() -> AccountRefused:
    return AccountRefused(
        400, "not_a_picture",
        "Il nodo accetta un'immagine PNG, JPEG o WebP.",
        "The node takes a PNG, JPEG or WebP picture.", formats=list(PICTURE_FORMATS))


def reencode(blob: bytes) -> bytes:
    """I byte mandati → il JPEG quadrato di 256 px, senza metadati. Un no con la
    sua ragione per tutto il resto."""
    if len(blob) > PICTURE_MAX_BYTES:
        raise too_big()
    kind = sniff(blob)
    if kind is None:
        raise _not_an_image()
    if not pillow_ok():
        raise AccountRefused(
            501, "no_pictures_here",
            "Questo nodo non sa ancora trattare le immagini (manca Pillow).",
            "This node cannot handle pictures yet (Pillow is missing).")
    import warnings

    from PIL import Image, ImageOps
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(blob)) as img:
                if (img.format or "").lower() not in ("png", "jpeg", "mpo", "webp"):
                    raise _not_an_image()
                width, height = img.size
                if width < 1 or height < 1 or width * height > PICTURE_MAX_PIXELS:
                    raise AccountRefused(
                        400, "picture_too_large",
                        "L'immagine ha troppi pixel: scegline una più piccola.",
                        "The picture has too many pixels: choose a smaller one.",
                        max_pixels=PICTURE_MAX_PIXELS)
                img.seek(0)                     # una WebP animata: il primo fotogramma
                img.load()
                img = ImageOps.exif_transpose(img)
                if img.mode in ("RGBA", "LA", "P", "PA"):
                    img = img.convert("RGBA")
                    ground = Image.new("RGB", img.size, (255, 255, 255))
                    ground.paste(img, mask=img.getchannel("A"))
                    img = ground
                else:
                    img = img.convert("RGB")
                img = ImageOps.fit(img, (PICTURE_SIDE, PICTURE_SIDE),
                                   method=Image.Resampling.LANCZOS)
                clean = Image.new("RGB", img.size)    # un'immagine nuova: nessun info
                clean.paste(img)
                out = io.BytesIO()
                clean.save(out, format="JPEG", quality=85, optimize=True)
                return out.getvalue()
    except AccountRefused:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise AccountRefused(
            400, "picture_too_large",
            "L'immagine ha troppi pixel: scegline una più piccola.",
            "The picture has too many pixels: choose a smaller one.",
            max_pixels=PICTURE_MAX_PIXELS) from None
    except Exception:                          # un file che non si lascia aprire
        raise _not_an_image() from None


def fingerprint(jpeg: bytes) -> str:
    return hashlib.sha256(jpeg).hexdigest()[:16]


class MemoryPictures:
    def __init__(self) -> None:
        self._blobs: Dict[str, bytes] = {}
        self._lock = threading.Lock()

    def get(self, orcid: str) -> Optional[bytes]:
        with self._lock:
            return self._blobs.get(orcid)

    def put(self, orcid: str, jpeg: bytes) -> None:
        with self._lock:
            self._blobs[orcid] = jpeg

    def remove(self, orcid: str) -> bool:
        with self._lock:
            return self._blobs.pop(orcid, None) is not None


class DirectoryPictures:
    """`pictures/<iD>.jpg` accanto a `people.json`, scritti per intero."""

    def __init__(self, root: str | os.PathLike[str]) -> None:
        self.root = pathlib.Path(root) / "pictures"
        self._lock = threading.Lock()

    def _path(self, orcid: str) -> pathlib.Path:
        safe = "".join(ch for ch in orcid if ch.isalnum() or ch == "-")
        return self.root / f"{safe}.jpg"

    def get(self, orcid: str) -> Optional[bytes]:
        path = self._path(orcid)
        return path.read_bytes() if path.is_file() else None

    def put(self, orcid: str, jpeg: bytes) -> None:
        with self._lock:
            self.root.mkdir(parents=True, exist_ok=True)
            path = self._path(orcid)
            tmp = path.with_suffix(".tmp")
            tmp.write_bytes(jpeg)
            tmp.replace(path)

    def remove(self, orcid: str) -> bool:
        with self._lock:
            path = self._path(orcid)
            if path.is_file():
                path.unlink()
                return True
            return False


def pictures_from_env(environ: Optional[Dict[str, str]] = None):
    env = environ if environ is not None else os.environ
    directory = env.get("EM_PEOPLE_DIR") or env.get("EM_ACL_DIR") or env.get("EM_SNAPSHOT_DIR")
    return DirectoryPictures(directory) if directory else MemoryPictures()


#: Le immagini del processo, come `people.PEOPLE_STORE` per il registro.
PICTURES = pictures_from_env()


# ── 4 · la password ──────────────────────────────────────────────────────────

def password_door() -> bool:
    """La capacità `my_account_password`: il nodo dà password sue (o ha utenti
    di collaudo) e sa controllarle adesso."""
    from . import field_entry, keycloak_admin, trial
    try:
        testers = trial.count()
    except (OSError, ValueError):
        testers = 0
    gives = node_kind.gives_field_passwords() or bool(testers)
    return bool(gives and keycloak_admin.admin().configured()
                and field_entry.signin().configured())


def password_here(person: Any) -> Dict[str, Any]:
    """Può questa persona cambiare qui la sua password? Con il minimo e la frase."""
    from . import field_entry, keycloak_admin, people
    gives = node_kind.gives_field_passwords() or people.is_trial_user(person)
    orcid = getattr(person, "orcid", None)
    if not gives:
        return {"here": False, "reason": "orcid_only",
                "it": ("Su questo nodo si accede con ORCID: non dà password sue. La password "
                       "di ORCID si cambia su orcid.org."),
                "en": ("On this node people log in with ORCID: it gives no passwords of its "
                       "own. The ORCID password is changed on orcid.org.")}
    ready = keycloak_admin.admin().configured() and field_entry.signin().configured()
    out: Dict[str, Any] = {"here": True, "ready": bool(ready),
                           "min_length": field_entry.min_length_for(orcid)}
    if not ready:
        out.update(reason="not_ready",
                   it=("Adesso questo nodo non può controllare le password: dillo a chi lo "
                       "gestisce."),
                   en=("This node cannot check passwords right now: tell whoever manages "
                       "it."))
    return out


def password_refused(reason: str, **extra: Any) -> AccountRefused:
    """Le frasi dei no di `POST /v1/me/password`."""
    words = {
        "orcid_only": (409, "Su questo nodo si accede con ORCID: la password si cambia su "
                            "orcid.org.",
                       "On this node people log in with ORCID: the password is changed on "
                       "orcid.org."),
        "not_ready": (503, "Adesso questo nodo non può controllare le password: dillo a chi "
                           "lo gestisce. La tua password resta quella di prima.",
                      "This node cannot check passwords right now: tell whoever manages it. "
                      "Your password stays as it was."),
        "wrong_password": (401, "La password attuale è un'altra. Riprova, oppure chiedi a chi "
                                "gestisce il nodo di rimetterla.",
                           "The current password is a different one. Try again, or ask "
                           "whoever manages the node to reset it."),
        "too_many": (429, "Dopo tante prove il nodo ti fa aspettare: riprova fra {s} secondi, "
                          "oppure chiedi a chi gestisce il nodo di togliere l'attesa.",
                     "After many tries the node makes you wait: try again in {s} seconds, or "
                     "ask whoever manages the node to lift the wait."),
        "first_time": (409, "Qui non hai ancora una password: la prima la scegli con il codice "
                            "della cartolina, oppure te la dà chi gestisce il nodo.",
                       "You have no password here yet: you choose the first one with the code "
                       "on your card, or whoever manages the node gives it to you."),
        "too_short": (400, "Scegli una password di almeno {n} caratteri.",
                      "Choose a password of at least {n} characters."),
        "same_as_before": (400, "Scegli una password diversa da quella attuale.",
                           "Choose a password different from the current one."),
    }
    status, it, en = words[reason]
    fill = {"s": extra.get("retry_after", 0), "n": extra.get("min_length", 0)}
    it, en = it.format(**fill), en.format(**fill)
    if reason == "wrong_password":
        seconds = int(extra.get("seconds") or 0)
        left = int(extra.get("tries_left") or 0)
        if seconds:
            it += f" Prima di riprovare aspetta {seconds} secondi."
            en += f" Wait {seconds} seconds before the next try."
        elif 0 < left <= 2:
            it += (f" Dopo {'un’altra prova' if left == 1 else 'altre due prove'} il nodo ti "
                   "fa aspettare qualche secondo.")
            en += (f" After {'one more try' if left == 1 else 'two more tries'} the node makes "
                   "you wait a few seconds.")
    return AccountRefused(status, reason, it, en, **extra)
